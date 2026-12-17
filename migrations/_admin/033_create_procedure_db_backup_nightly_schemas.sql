-- The backup (ADR 0009), replacing 031's. The same procedure also takes the
-- pre-upgrade backup of Keycloak's schema (ADR 0004, #206), so that dump is
-- made, encrypted, labeled and uploaded by the code that runs every night.
-- Four parameters, each defaulting to the nightly's:
--   p_schemas  a comma-separated list of SVC_ users, each of which must
--              exist; null, every service schema and runtime user;
--   p_prefix   the bucket's folder, such as pre-upgrade/; only nightly/
--              also copies the month's first dump to monthly/;
--   p_name     the dump's name, for a caller that waits on its backup_log
--              row; null, namuroh-<time>;
--   p_retry    false: no room, or the run lock taken, fails at once, for a
--              caller that waits (the deployer) and tries again itself.
-- Run as db_backup: by the job DB_BACKUP.NIGHTLY, and by a one-off job the
-- runner makes (tools/migrate/migrate.py pre-upgrade-backup). Invoker's
-- rights, so its roles work (a definer-rights procedure fails with
-- ORA-31631); and what only the roles carry (DBMS_LOCK, v$, dba_users,
-- DBMS_CLOUD) is reached through dynamic SQL, since stored code compiles
-- without roles.
--   1. Takes the migrations' run lock, NAMUROH_MIGRATE (ADR 0003), or tries
--      again in 15 minutes.
--   2. Needs 6 free sessions (ADR 0010), or tries again in 15 minutes. Gives
--      up 6 hours past its time; the outside check then alerts.
--   3. Takes one SCN; fingerprints the schemas as of it (db_backup.fingerprint,
--      032: those exported, no more), then exports them and their users as
--      of the same SCN. A failed fingerprint doesn't stop the backup: the
--      outcome says so, and the drill fails.
--   4. p_bucket_uri given (production): encrypted with the newest dump
--      password and compressed; uploaded with its password's version
--      (<name>.version, the number alone, first, so no dump goes up
--      without it) and its fingerprint (<name>.json) under p_prefix, and,
--      from nightly/, under monthly/ too if this month has none yet; then
--      the local files go. A newest row with no version (019's, before the
--      runner stores one) leaves the dump unlabeled, and the outcome says
--      so. 'none' (Oracle Free, which can't encrypt or upload): plain, kept
--      in DATA_PUMP_DIR, for tests.
-- Each run leaves a row in db_backup.backup_log.
create or replace procedure db_backup.nightly_backup (
  p_bucket_uri varchar2,
  p_due        timestamp with time zone default null,
  p_min_free   pls_integer default 6,
  p_schemas    varchar2 default null,
  p_prefix     varchar2 default 'nightly/',
  p_name       varchar2 default null,
  p_retry      boolean default true
) authid current_user as
  c_lock_name constant varchar2(30) := 'NAMUROH_MIGRATE';
  l_due       timestamp with time zone := nvl(p_due, systimestamp);
  l_cloud     boolean := lower(p_bucket_uri) <> 'none';
  l_log_id    rowid;
  l_lock      varchar2(128);
  l_locked    boolean := false;
  l_rc        integer;
  l_limit     pls_integer;
  l_used      pls_integer;
  l_list      varchar2(4000) := upper(replace(p_schemas, ' '));
  l_schemas   varchar2(4000);
  l_found     pls_integer;
  l_stamp     varchar2(20) := to_char(sys_extract_utc(systimestamp), 'YYYY-MM-DD"T"HH24-MI-SS"Z"');
  l_name      varchar2(100) := nvl(p_name, 'namuroh-' || l_stamp);
  l_h         number;
  l_state     varchar2(30);
  l_password  varchar2(128);
  l_version   number;
  l_monthly   pls_integer := 1;
  l_scn       number;
  l_fp        clob;
  l_fp_error  varchar2(1000);
  l_blob      blob;
  l_dest      integer := 1;
  l_src       integer := 1;
  l_ctx       integer := dbms_lob.default_lang_ctx;
  l_warn      integer;

  procedure put_fingerprint(p_uri varchar2) is
  begin
    execute immediate 'begin dbms_cloud.put_object(credential_name => ''OCI$RESOURCE_PRINCIPAL'','
                      || ' object_uri => :u, contents => :b); end;' using p_uri, l_blob;
  end;

  -- The password's version, as text, beside the dump.
  procedure put_version(p_uri varchar2) is
    l_text blob := to_blob(utl_raw.cast_to_raw(to_char(l_version, 'TM9')));
  begin
    execute immediate 'begin dbms_cloud.put_object(credential_name => ''OCI$RESOURCE_PRINCIPAL'','
                      || ' object_uri => :u, contents => :b); end;' using p_uri, l_text;
  end;

  -- Data Pump's own error lines, which ORA-39006 alone doesn't give.
  function pump_errors return varchar2 is
    l_out    varchar2(4000);
    l_status ku$_status;
    l_st     varchar2(30);
  begin
    if l_h is null then return null; end if;
    dbms_datapump.get_status(l_h, dbms_datapump.ku$_status_job_error, 0, l_st, l_status);
    if l_status.error is not null then
      for i in 1 .. l_status.error.count loop
        l_out := substr(l_out || ' | ' || l_status.error(i).logtext, 1, 3000);
      end loop;
    end if;
    return l_out;
  exception
    when others then return null;
  end;

  procedure finish(p_outcome varchar2) is
  begin
    update db_backup.backup_log set finished = systimestamp, outcome = substr(p_outcome, 1, 4000)
     where rowid = l_log_id;
    commit;
  end;

  procedure release_lock is
  begin
    if l_locked then
      execute immediate 'begin :r := dbms_lock.release(:h); end;' using out l_rc, in l_lock;
      l_locked := false;
    end if;
  end;

  -- Another try in 15 minutes, as a one-off job, until 6 hours past the
  -- time. Without p_retry, a failure now.
  procedure retry(p_why varchar2) is
  begin
    release_lock;
    if not p_retry then
      finish('failed: ' || p_why);
      return;
    end if;
    if systimestamp > l_due + interval '6' hour then
      finish('failed: ' || p_why || '; gave up, 6 hours past its time');
      return;
    end if;
    dbms_scheduler.create_job(
      job_name   => dbms_scheduler.generate_job_name('BACKUP_RETRY_'),
      job_type   => 'PLSQL_BLOCK',
      job_action => 'begin db_backup.nightly_backup(p_bucket_uri => ' || dbms_assert.enquote_literal(p_bucket_uri)
                    || ', p_due => to_timestamp_tz(' || dbms_assert.enquote_literal(to_char(l_due, 'YYYY-MM-DD HH24:MI:SS.FF TZH:TZM'))
                    || ', ''YYYY-MM-DD HH24:MI:SS.FF TZH:TZM''), p_min_free => ' || p_min_free
                    || ', p_schemas => ' || case when l_list is null then 'null' else dbms_assert.enquote_literal(l_list) end
                    || ', p_prefix => ' || dbms_assert.enquote_literal(p_prefix) || '); end;',
      start_date => systimestamp + interval '15' minute,
      enabled    => true,
      auto_drop  => true,
      comments   => 'namuroh''s backup, again: ' || substr(p_why, 1, 200));
    finish('retry: ' || p_why);
  end;
begin
  -- What goes into file and object names, and the list: plain names only.
  if not regexp_like(l_name, '^[A-Za-z0-9][A-Za-z0-9.-]{0,79}$')
     or not regexp_like(p_prefix, '^[a-z][a-z-]{0,30}/$')
     or (l_list is not null and not regexp_like(l_list, '^SVC_[A-Z0-9_]+(,SVC_[A-Z0-9_]+)*$')) then
    raise_application_error(-20004, 'namuroh backup: not a name, folder or list of SVC_ users: '
                            || substr(l_name || ' ' || p_prefix || ' ' || l_list, 1, 300));
  end if;
  insert into db_backup.backup_log (name) values (l_name) returning rowid into l_log_id;
  commit;

  -- 1. The migrations' run lock, without waiting.
  execute immediate 'begin dbms_lock.allocate_unique(:n, :h); end;' using in c_lock_name, out l_lock;
  execute immediate 'begin :r := dbms_lock.request(lockhandle => :h, lockmode => 6, timeout => 0,'
                    || ' release_on_commit => false); end;' using out l_rc, in l_lock;
  if l_rc = 1 then
    retry('a migration or another backup holds the run lock');
    return;
  elsif l_rc not in (0, 4) then
    finish('failed: dbms_lock.request returned ' || l_rc);
    raise_application_error(-20001, 'namuroh backup: dbms_lock.request returned ' || l_rc);
  end if;
  l_locked := true;

  -- 2. Room: its 3 sessions, and 3 kept free for ADMIN and Oracle.
  execute immediate 'select to_number(value) from v$parameter where name = ''sessions''' into l_limit;
  execute immediate 'select count(*) from v$session' into l_used;
  if l_limit - l_used < p_min_free then
    retry((l_limit - l_used) || ' sessions free, ' || p_min_free || ' needed');
    return;
  end if;

  -- 3. The schemas and their users, every SVC_ one or those listed, as of
  --    one moment.
  execute immediate q'[select listagg('''' || username || '''', ',') within group (order by username), count(*)
                        from dba_users where username like 'SVC\_%' escape '\'
                         and (:l1 is null or instr(',' || :l2 || ',', ',' || username || ',') > 0)]'
                    into l_schemas, l_found using l_list, l_list;
  if l_schemas is null or (l_list is not null and l_found <> regexp_count(l_list, ',') + 1) then
    finish('failed: ' || case when l_list is null then 'no SVC_ schemas to back up'
                              else 'not every user listed exists: ' || l_list end);
    release_lock;
    raise_application_error(-20002, 'namuroh backup: no such schemas to back up');
  end if;
  -- One SCN for the fingerprint and the export, both under the run lock.
  execute immediate 'select current_scn from v$database' into l_scn;
  begin
    l_fp := db_backup.fingerprint(l_scn, l_list);
    update db_backup.backup_log set fingerprint = l_fp where rowid = l_log_id;
    commit;
  exception
    when others then
      l_fp_error := substr(sqlerrm, 1, 1000);
  end;

  l_h := dbms_datapump.open(operation => 'EXPORT', job_mode => 'SCHEMA',
                            job_name => 'NAMUROH_' || to_char(systimestamp, 'YYYYMMDDHH24MISSFF3'));
  dbms_datapump.add_file(l_h, l_name || '.dmp', 'DATA_PUMP_DIR');
  dbms_datapump.add_file(l_h, l_name || '.log', 'DATA_PUMP_DIR', filetype => dbms_datapump.ku$_file_type_log_file);
  dbms_datapump.metadata_filter(l_h, 'SCHEMA_EXPR', 'IN (' || l_schemas || ')');
  dbms_datapump.set_parameter(l_h, 'FLASHBACK_SCN', l_scn);
  if l_cloud then
    -- The newest row, as the runner reads it (tools/migrate/migrate.py).
    select password, version into l_password, l_version from db_backup.backup_secret
     order by created desc, version desc nulls last fetch first 1 rows only;
    update db_backup.backup_log set password_version = l_version where rowid = l_log_id;
    commit;
    dbms_datapump.set_parameter(l_h, 'COMPRESSION', 'ALL');
    dbms_datapump.set_parameter(l_h, 'ENCRYPTION', 'ALL');
    dbms_datapump.set_parameter(l_h, 'ENCRYPTION_MODE', 'PASSWORD');
    dbms_datapump.set_parameter(l_h, 'ENCRYPTION_PASSWORD', l_password);
  end if;
  dbms_datapump.start_job(l_h);
  dbms_datapump.wait_for_job(l_h, l_state);
  if l_state <> 'COMPLETED' then
    finish('failed: Data Pump ended ' || l_state);
    release_lock;
    raise_application_error(-20003, 'namuroh backup: Data Pump ended ' || l_state);
  end if;
  release_lock;

  -- 4. Upload, then the local files go: they count against the database's
  --    20 GB. The first good nightly dump of each month goes under monthly/
  --    too.
  if l_cloud then
    if l_version is not null then
      put_version(p_uri => p_bucket_uri || p_prefix || l_name || '.version');
    end if;
    if l_fp is not null then
      dbms_lob.createtemporary(l_blob, true);
      dbms_lob.converttoblob(l_blob, l_fp, dbms_lob.lobmaxsize, l_dest, l_src, nls_charset_id('AL32UTF8'), l_ctx, l_warn);
      put_fingerprint(p_uri => p_bucket_uri || p_prefix || l_name || '.json');
    end if;
    for f in (select l_name || '.dmp' file_name from dual union all select l_name || '.log' from dual) loop
      execute immediate 'begin dbms_cloud.put_object(credential_name => ''OCI$RESOURCE_PRINCIPAL'','
                        || ' object_uri => :u, directory_name => ''DATA_PUMP_DIR'', file_name => :f); end;'
                        using p_bucket_uri || p_prefix || f.file_name, f.file_name;
    end loop;
    if p_prefix = 'nightly/' then
      execute immediate 'select count(*) from dbms_cloud.list_objects(''OCI$RESOURCE_PRINCIPAL'', :u)'
                        || ' where object_name like :p'
                        into l_monthly using p_bucket_uri || 'monthly/', 'namuroh-' || substr(l_stamp, 1, 7) || '-%.dmp';
    end if;
    if l_monthly = 0 then
      if l_version is not null then
        put_version(p_uri => p_bucket_uri || 'monthly/' || l_name || '.version');
      end if;
      for f in (select l_name || '.dmp' file_name from dual union all select l_name || '.log' from dual) loop
        execute immediate 'begin dbms_cloud.put_object(credential_name => ''OCI$RESOURCE_PRINCIPAL'','
                          || ' object_uri => :u, directory_name => ''DATA_PUMP_DIR'', file_name => :f); end;'
                          using p_bucket_uri || 'monthly/' || f.file_name, f.file_name;
      end loop;
      if l_fp is not null then
        put_fingerprint(p_uri => p_bucket_uri || 'monthly/' || l_name || '.json');
      end if;
    end if;
    for f in (select l_name || '.dmp' file_name from dual union all select l_name || '.log' from dual) loop
      execute immediate 'begin dbms_cloud.delete_file(directory_name => ''DATA_PUMP_DIR'', file_name => :f); end;'
                        using f.file_name;
    end loop;
    finish('done: ' || p_prefix || l_name || '.dmp' || case when l_monthly = 0 then ', and monthly/' end
           || case when l_version is null then '; unlabeled: the newest dump password has no version' end
           || case when l_fp_error is not null then '; no fingerprint: ' || l_fp_error end);
  else
    finish('done: ' || l_name || '.dmp, kept in DATA_PUMP_DIR (no bucket)'
           || case when l_fp_error is not null then '; no fingerprint: ' || l_fp_error end);
  end if;
exception
  when others then
    -- Not the failures above, which already said why and raised; and not a
    -- refused name (-20004), which left no row.
    if sqlcode not between -20004 and -20001 then
      finish('failed: ' || sqlerrm || pump_errors);
    end if;
    release_lock;
    raise;
end;
