//! The scheduled fetch, inside the service: a tokio interval. Runs one at a
//! time, since the loop awaits each run before its next tick (and missed
//! ticks are skipped, not bunched); across instances, the feed's row is
//! locked for the write (`FOR UPDATE NOWAIT`), so a second instance skips.
//! On shutdown a fetch in flight is dropped, and a write in flight finishes.
//! The first run waits until `every` after the stored as-of time, so a
//! restart doesn't fetch again early.

use std::time::Duration;

use tokio::{sync::watch, time::MissedTickBehavior};

use crate::{
    db::{Db, DbError},
    fetch::{Fetcher, Outcome},
};

pub struct Job {
    pub db: Db,
    pub fetcher: Fetcher,
    pub every: Duration,
    pub keep_days: i64,
}

impl Job {
    pub async fn run(self, mut stop: watch::Receiver<bool>) {
        let first = match self.db.feed_state().await {
            Ok(s) => s.checked_ms.map_or(Duration::ZERO, |at| {
                let due = at + self.every.as_millis() as i64 - crate::time::now_ms();
                Duration::from_millis(due.max(0) as u64)
            }),
            Err(e) => {
                tracing::warn!(error = %e, "couldn't read the feed's state; fetching now");
                Duration::ZERO
            }
        };
        let mut tick = tokio::time::interval_at(tokio::time::Instant::now() + first, self.every);
        tick.set_missed_tick_behavior(MissedTickBehavior::Skip);
        loop {
            tokio::select! {
                _ = tick.tick() => {}
                _ = stop.wait_for(|s| *s) => return,
            }
            // The fetch is cancellable; the write isn't, and is awaited.
            let fetched = tokio::select! {
                r = self.fetch() => r,
                _ = stop.wait_for(|s| *s) => {
                    tracing::info!("stopping: dropped a fetch in flight");
                    return;
                }
            };
            if let Some(write) = fetched {
                self.write(write).await;
            }
        }
    }

    async fn fetch(&self) -> Option<Result<Outcome, String>> {
        let ims = match self.db.feed_state().await {
            Ok(s) => s.last_modified,
            Err(e) => {
                tracing::warn!(error = %e, "couldn't read the feed's state; skipping this run");
                return None;
            }
        };
        let t = std::time::Instant::now();
        let r = self.fetcher.fetch(ims.as_deref()).await;
        let ms = t.elapsed().as_millis() as u64;
        Some(match r {
            Ok(o) => Ok(o),
            Err(f) => {
                tracing::warn!(attempts = f.attempts, why = %f.why, ms, "fetch failed; keeping the last good data");
                Err(f.why)
            }
        })
    }

    async fn write(&self, r: Result<Outcome, String>) {
        let done = match r {
            Ok(Outcome::NotModified) => self.db.touch_feed().await.map(|_| {
                tracing::info!("304: the data is still current");
            }),
            Ok(Outcome::Feed {
                rows,
                generated_ms,
                last_modified,
            }) => {
                let n = rows.len();
                self.db
                    .write_feed(rows, generated_ms, last_modified, self.keep_days)
                    .await
                    .map(|w| {
                        tracing::info!(
                            features = n,
                            merged = w.merged,
                            deleted = w.deleted,
                            write_ms = w.ms as u64,
                            "wrote the feed"
                        );
                    })
            }
            Err(why) => self.db.fail_feed(why).await,
        };
        match done {
            Ok(()) => {}
            Err(DbError::Locked) => tracing::info!("another instance is writing the feed; skipped"),
            Err(e) => tracing::warn!(error = %e, "couldn't write the feed"),
        }
    }
}
