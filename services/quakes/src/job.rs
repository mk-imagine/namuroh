//! The scheduled fetch, inside the service (ADR 0021): a tokio interval.
//! - **One run at a time:** the loop awaits each run before its next tick,
//!   and missed ticks are skipped, never bunched. Across instances, as in an
//!   overlapping deploy, every write locks the feed's row first
//!   (`FOR UPDATE NOWAIT`), so a second instance skips.
//! - **At start** it waits until its interval has passed since the stored
//!   "as of", so a deploy or a restart doesn't fetch early.
//! - **On shutdown** a fetch in flight is dropped (it's a future); a write
//!   that has started finishes, and `main` waits for it within Docker's 10 s.
//! - **What it writes:** a good fetch, in one transaction; a 304 moves "as
//!   of" on; a failure is counted, with why, and changes nothing else, so
//!   the last good data stays however long the source is down.

use std::{future::Future, sync::Arc, time::Duration};

use tokio::{sync::watch, time::MissedTickBehavior};

use crate::{
    db::{Db, DbError, FeedState, Written},
    fetch::{Conditions, Feed, Fetcher, Outcome},
    status::Status,
    time::now_ms,
};

/// What the job reads and writes: the database, or a stand-in in tests.
pub trait Store: Send + Sync + 'static {
    fn state(&self) -> impl Future<Output = Result<FeedState, DbError>> + Send;
    fn write(
        &self,
        feed: Feed,
        keep_days: i64,
    ) -> impl Future<Output = Result<(FeedState, Written), DbError>> + Send;
    fn touch(&self) -> impl Future<Output = Result<FeedState, DbError>> + Send;
    fn fail(
        &self,
        why: String,
        invalid: bool,
    ) -> impl Future<Output = Result<FeedState, DbError>> + Send;
}

impl Store for Db {
    fn state(&self) -> impl Future<Output = Result<FeedState, DbError>> + Send {
        self.feed_state()
    }
    fn write(
        &self,
        feed: Feed,
        keep_days: i64,
    ) -> impl Future<Output = Result<(FeedState, Written), DbError>> + Send {
        self.write_feed(feed, keep_days)
    }
    fn touch(&self) -> impl Future<Output = Result<FeedState, DbError>> + Send {
        self.touch_feed()
    }
    fn fail(
        &self,
        why: String,
        invalid: bool,
    ) -> impl Future<Output = Result<FeedState, DbError>> + Send {
        self.fail_feed(why, invalid)
    }
}

pub struct Job<S> {
    pub store: S,
    pub fetcher: Fetcher,
    pub every: Duration,
    pub keep_days: i64,
    /// What the job last read or wrote, for the liveness listener's /feed.
    pub status: Arc<Status>,
}

/// What one run did.
#[derive(Debug, PartialEq)]
pub enum Ran {
    Wrote {
        features: usize,
        merged: u64,
        deleted: u64,
    },
    NotModified,
    Failed {
        invalid: bool,
    },
    /// Another instance held the feed's row, or the state couldn't be read
    /// or written: nothing changed.
    Skipped,
}

/// How long to wait before the first run: until `every` after the stored
/// as-of time, or now if there's none or it's long past.
pub fn first_delay(checked_ms: Option<i64>, every: Duration, now_ms: i64) -> Duration {
    checked_ms.map_or(Duration::ZERO, |at| {
        let due = at.saturating_add(every.as_millis() as i64) - now_ms;
        Duration::from_millis(due.clamp(0, every.as_millis() as i64) as u64)
    })
}

impl<S: Store> Job<S> {
    pub async fn run(self, mut stop: watch::Receiver<bool>) {
        let first = match self.store.state().await {
            Ok(s) => {
                let d = first_delay(s.checked_ms, self.every, now_ms());
                self.status.set(s);
                d
            }
            Err(e) => {
                tracing::warn!(error = %e, "couldn't read the feed's state; fetching now");
                Duration::ZERO
            }
        };
        tracing::info!(
            first_s = first.as_secs(),
            every_s = self.every.as_secs(),
            "the feed's job is scheduled"
        );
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
            if let Some(r) = fetched {
                self.write(r).await;
            }
        }
    }

    /// One run, start to end, uncancelled: for tests.
    pub async fn once(&self) -> Ran {
        match self.fetch().await {
            Some(r) => self.write(r).await,
            None => Ran::Skipped,
        }
    }

    async fn fetch(&self) -> Option<Result<Outcome, (String, bool)>> {
        let cond = match self.store.state().await {
            Ok(s) => {
                let c = Conditions {
                    last_modified: s.last_modified.clone(),
                    etag: s.etag.clone(),
                };
                self.status.set(s);
                c
            }
            Err(e) => {
                tracing::warn!(error = %e, "couldn't read the feed's state; skipping this run");
                return None;
            }
        };
        let t = std::time::Instant::now();
        let r = self.fetcher.fetch(&cond).await;
        let ms = t.elapsed().as_millis() as u64;
        Some(match r {
            Ok(o) => Ok(o),
            Err(f) => {
                tracing::warn!(attempts = f.attempts, invalid = f.invalid, why = %f.why, ms,
                    "fetch failed; keeping the last good data");
                Err((f.why, f.invalid))
            }
        })
    }

    async fn write(&self, r: Result<Outcome, (String, bool)>) -> Ran {
        let (done, ran) = match r {
            Ok(Outcome::NotModified) => (self.store.touch().await, Ran::NotModified),
            Ok(Outcome::Feed(feed)) => {
                let features = feed.rows.len();
                match self.store.write(feed, self.keep_days).await {
                    Ok((state, w)) => {
                        tracing::info!(
                            features,
                            merged = w.merged,
                            deleted = w.deleted,
                            write_ms = w.ms as u64,
                            "wrote the feed"
                        );
                        let ran = Ran::Wrote {
                            features,
                            merged: w.merged,
                            deleted: w.deleted,
                        };
                        (Ok(state), ran)
                    }
                    Err(e) => (Err(e), Ran::Skipped),
                }
            }
            Err((why, invalid)) => (self.store.fail(why, invalid).await, Ran::Failed { invalid }),
        };
        match done {
            Ok(state) => {
                if ran == Ran::NotModified {
                    tracing::info!("304: the data is still current");
                }
                if state.invalid >= 3 {
                    tracing::error!(
                        invalid = state.invalid,
                        "the feed has failed validation in every run since its last good one"
                    );
                }
                self.status.set(state);
                ran
            }
            Err(DbError::Locked) => {
                tracing::info!("another instance is writing the feed; skipped");
                Ran::Skipped
            }
            Err(e) => {
                tracing::warn!(error = %e, "couldn't write the feed");
                Ran::Skipped
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fetch::tests::SAMPLE;
    use axum::{http::StatusCode, response::IntoResponse};
    use std::sync::{
        Mutex,
        atomic::{AtomicU32, AtomicUsize, Ordering},
    };

    /// The store in memory, recording each call.
    #[derive(Default)]
    struct Memory {
        state: Mutex<FeedState>,
        calls: Mutex<Vec<String>>,
    }

    impl Store for Arc<Memory> {
        async fn state(&self) -> Result<FeedState, DbError> {
            Ok(self.state.lock().unwrap().clone())
        }
        async fn write(&self, feed: Feed, _: i64) -> Result<(FeedState, Written), DbError> {
            self.calls
                .lock()
                .unwrap()
                .push(format!("write {}", feed.rows.len()));
            let mut s = self.state.lock().unwrap();
            *s = FeedState {
                checked_ms: Some(now_ms()),
                last_modified: feed.last_modified,
                ..FeedState::default()
            };
            Ok((
                s.clone(),
                Written {
                    merged: feed.rows.len() as u64,
                    deleted: 0,
                    ms: 0,
                },
            ))
        }
        async fn touch(&self) -> Result<FeedState, DbError> {
            self.calls.lock().unwrap().push("touch".into());
            let mut s = self.state.lock().unwrap();
            s.checked_ms = Some(now_ms());
            (s.failures, s.invalid) = (0, 0);
            Ok(s.clone())
        }
        async fn fail(&self, why: String, invalid: bool) -> Result<FeedState, DbError> {
            self.calls
                .lock()
                .unwrap()
                .push(format!("fail invalid={invalid}"));
            let mut s = self.state.lock().unwrap();
            s.failures += 1;
            s.invalid += i64::from(invalid);
            s.last_error = Some(why);
            Ok(s.clone())
        }
    }

    /// A feed that answers each request with the next (status, body), the
    /// last repeated, each after `delay`; counts requests, and the most in
    /// flight at once.
    async fn feed(
        plan: Vec<(u16, String)>,
        delay: Duration,
    ) -> (String, Arc<AtomicU32>, Arc<AtomicUsize>) {
        let hits = Arc::new(AtomicU32::new(0));
        let in_flight = Arc::new(AtomicUsize::new(0));
        let most = Arc::new(AtomicUsize::new(0));
        let (h, f, m) = (hits.clone(), in_flight.clone(), most.clone());
        let app = axum::Router::new().route(
            "/feed",
            axum::routing::get(move || {
                let (h, f, m, plan) = (h.clone(), f.clone(), m.clone(), plan.clone());
                async move {
                    let i = h.fetch_add(1, Ordering::SeqCst) as usize;
                    let now = f.fetch_add(1, Ordering::SeqCst) + 1;
                    m.fetch_max(now, Ordering::SeqCst);
                    tokio::time::sleep(delay).await;
                    f.fetch_sub(1, Ordering::SeqCst);
                    let (status, body) = plan[i.min(plan.len() - 1)].clone();
                    (StatusCode::from_u16(status).unwrap(), body).into_response()
                }
            }),
        );
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}/feed", l.local_addr().unwrap());
        tokio::spawn(async move { axum::serve(l, app).await.unwrap() });
        (url, hits, most)
    }

    fn job(url: String, every: Duration) -> (Job<Arc<Memory>>, Arc<Memory>) {
        let mem = Arc::new(Memory::default());
        let fetcher =
            Fetcher::new(crate::fetch::client(), url).with_backoff(Duration::from_millis(10));
        (
            Job {
                store: mem.clone(),
                fetcher,
                every,
                keep_days: 30,
                status: Arc::new(Status::new()),
            },
            mem,
        )
    }

    #[test]
    fn the_first_run_waits_for_the_interval_since_as_of() {
        let every = Duration::from_secs(900);
        assert_eq!(first_delay(None, every, 1_000_000), Duration::ZERO);
        assert_eq!(
            first_delay(Some(1_000_000 - 600_000), every, 1_000_000),
            Duration::from_secs(300)
        );
        assert_eq!(first_delay(Some(0), every, 1_000_000_000), Duration::ZERO);
        // A clock that stepped back never waits longer than one interval.
        assert_eq!(
            first_delay(Some(1_000_000 + 3_600_000), every, 1_000_000),
            every
        );
    }

    #[tokio::test]
    async fn each_outcome_writes_what_it_should() {
        let broken = SAMPLE.replacen("\"coordinates\":[", "\"coordinates\":[0,200,", 1);
        let (url, _, _) = feed(
            vec![
                (200, SAMPLE.into()),
                (304, String::new()),
                (200, broken),
                (500, String::new()),
                (500, String::new()),
                (500, String::new()),
                (200, SAMPLE.into()),
            ],
            Duration::ZERO,
        )
        .await;
        let (j, mem) = job(url, Duration::from_secs(60));
        assert_eq!(
            j.once().await,
            Ran::Wrote {
                features: 50,
                merged: 50,
                deleted: 0
            }
        );
        assert_eq!(j.once().await, Ran::NotModified);
        assert_eq!(j.once().await, Ran::Failed { invalid: true });
        assert_eq!(j.status.get().unwrap().invalid, 1);
        assert_eq!(j.once().await, Ran::Failed { invalid: false });
        let s = j.status.get().unwrap();
        assert_eq!(
            (s.failures, s.invalid),
            (2, 1),
            "a network failure leaves invalid as it is"
        );
        assert_eq!(
            j.once().await,
            Ran::Wrote {
                features: 50,
                merged: 50,
                deleted: 0
            }
        );
        // A broken feed never reaches write: it's refused before anything is built.
        assert_eq!(
            *mem.calls.lock().unwrap(),
            [
                "write 50",
                "touch",
                "fail invalid=true",
                "fail invalid=false",
                "write 50"
            ]
        );
        let s = j.status.get().unwrap();
        assert_eq!((s.failures, s.invalid), (0, 0));
    }

    #[tokio::test]
    async fn runs_never_overlap_and_missed_ticks_are_skipped() {
        // Each fetch takes 300 ms; the interval is 50 ms.
        let (url, hits, most) = feed(vec![(304, String::new())], Duration::from_millis(300)).await;
        let (j, _) = job(url, Duration::from_millis(50));
        let (stop_tx, stop_rx) = watch::channel(false);
        let task = tokio::spawn(j.run(stop_rx));
        tokio::time::sleep(Duration::from_millis(1_250)).await;
        stop_tx.send(true).unwrap();
        task.await.unwrap();
        assert_eq!(most.load(Ordering::SeqCst), 1, "two runs at once");
        let n = hits.load(Ordering::SeqCst);
        assert!(
            (3..=5).contains(&n),
            "{n} runs in 1.25 s at 300 ms each: ticks bunched or lost"
        );
    }

    #[tokio::test]
    async fn a_stop_drops_a_fetch_in_flight_at_once() {
        let (url, hits, _) = feed(vec![(200, SAMPLE.into())], Duration::from_secs(20)).await;
        let (j, mem) = job(url, Duration::from_secs(60));
        let (stop_tx, stop_rx) = watch::channel(false);
        let task = tokio::spawn(j.run(stop_rx));
        tokio::time::sleep(Duration::from_millis(200)).await;
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        let t = std::time::Instant::now();
        stop_tx.send(true).unwrap();
        task.await.unwrap();
        assert!(
            t.elapsed() < Duration::from_millis(500),
            "{:?}",
            t.elapsed()
        );
        assert!(mem.calls.lock().unwrap().is_empty(), "nothing written");
    }
}
