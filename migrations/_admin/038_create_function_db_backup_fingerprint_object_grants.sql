-- The fingerprint (ADR 0009, the drill), replacing 032's: it also lists
-- object grants on the service schemas' own objects to their users, so a
-- grant on one table survives a restore or the check says it doesn't. The
-- pages service's runtime user writes svc_pages.pages through one
-- (svc_pages/004), the first object grant; until now every runtime user's
-- grants were schema privileges, which 'schema grants' covers. Otherwise as
-- 032: p_schemas, a comma-separated list of SVC_ users, limits it to those;
-- null, every service schema.
--   tables: each table's row count and an order-independent hash of its
--           rows, as of p_scn (flashback query), or now;
--   users, system, schema and object grants, quotas, objects: the users',
--           now.
-- The backup takes it at the export's SCN, while it holds the run lock, so
-- no migration changes the dictionary meanwhile; the restore drill takes it
-- on the restored copy, with this same function, and compares.
-- Each column is hashed by type; a LOB, by its length and the hashes of its
-- first and last 4,000 characters (2,000 bytes for a BLOB), since SQL can't
-- hash a whole LOB without DBMS_CRYPTO. A column type it has no rule for
-- raises, so a new type is noticed instead of skipped.
-- Invoker's rights: the dictionary views and flashback queries come from the
-- caller's roles, through dynamic SQL. The list is bound, never pasted in.
create or replace function db_backup.fingerprint (
  p_scn     number default null,
  p_schemas varchar2 default null
) return clob authid current_user as
  type t_cur is ref cursor;
  l_scn    number := p_scn;
  l_list   varchar2(4000) := upper(replace(p_schemas, ' '));
  l_out    json_object_t := json_object_t();
  l_tables json_object_t := json_object_t();
  l_cur    t_cur;
  l_owner  varchar2(128);
  l_table  varchar2(128);
  l_cols   varchar2(32767);
  l_count  number;
  l_sum    number;
  l_ccur   t_cur;
  l_col    varchar2(128);
  l_type   varchar2(128);

  -- Whether a row's user is in the list (all of them, with none).
  function listed(p_col varchar2) return varchar2 is
  begin
    return ' and (:l1 is null or instr('','' || :l2 || '','', '','' || ' || p_col || ' || '','') > 0)';
  end;

  function col_expr(p_col varchar2, p_type varchar2, p_where varchar2) return varchar2 is
    c varchar2(200) := '"' || p_col || '"';
  begin
    if p_type in ('VARCHAR2', 'NVARCHAR2', 'CHAR', 'NCHAR') then
      return c;
    elsif p_type in ('NUMBER', 'FLOAT', 'BINARY_FLOAT', 'BINARY_DOUBLE') then
      return 'to_char(' || c || ', ''TM9'', ''NLS_NUMERIC_CHARACTERS=''''.,'''''')';
    elsif p_type = 'DATE' then
      return 'to_char(' || c || ', ''YYYY-MM-DD HH24:MI:SS'')';
    elsif p_type like 'TIMESTAMP(%) WITH%TIME ZONE' then
      return 'to_char(sys_extract_utc(' || c || '), ''YYYY-MM-DD HH24:MI:SS.FF9'')';
    elsif p_type like 'TIMESTAMP(%)' then
      return 'to_char(' || c || ', ''YYYY-MM-DD HH24:MI:SS.FF9'')';
    elsif p_type = 'RAW' then
      return 'rawtohex(' || c || ')';
    elsif p_type = 'BOOLEAN' then
      return 'case when ' || c || ' then ''1'' when not ' || c || ' then ''0'' end';
    elsif p_type in ('CLOB', 'NCLOB') then
      return 'dbms_lob.getlength(' || c || ') || '':'' || standard_hash(dbms_lob.substr(' || c || ', 4000, 1), ''MD5'')'
             || ' || '':'' || standard_hash(dbms_lob.substr(' || c || ', 4000, greatest(1, dbms_lob.getlength(' || c
             || ') - 3999)), ''MD5'')';
    elsif p_type = 'BLOB' then
      return 'dbms_lob.getlength(' || c || ') || '':'' || standard_hash(dbms_lob.substr(' || c || ', 2000, 1), ''MD5'')'
             || ' || '':'' || standard_hash(dbms_lob.substr(' || c || ', 2000, greatest(1, dbms_lob.getlength(' || c
             || ') - 1999)), ''MD5'')';
    end if;
    raise_application_error(-20010, 'fingerprint: no rule for type ' || p_type || ' (' || p_where || ')');
  end;

  -- One dictionary query's rows, each as 'a|b|c', in order: p_select, then
  -- the list's filter on p_col, then p_rest.
  function rows_of(p_select varchar2, p_col varchar2, p_rest varchar2) return json_array_t is
    l_arr json_array_t := json_array_t();
    l_row varchar2(4000);
    c     t_cur;
  begin
    open c for p_select || listed(p_col) || ' ' || p_rest using l_list, l_list;
    loop
      fetch c into l_row;
      exit when c%notfound;
      l_arr.append(l_row);
    end loop;
    close c;
    return l_arr;
  end;
begin
  if l_scn is null then
    execute immediate 'select current_scn from v$database' into l_scn;
  end if;
  open l_cur for q'[select owner, table_name from dba_tables
                     where owner like 'SVC\_%' escape '\' and nested = 'NO' and secondary = 'N'
                       and temporary = 'N' and (iot_type is null or iot_type = 'IOT')]'
                 || listed('owner') || ' order by owner, table_name' using l_list, l_list;
  loop
    fetch l_cur into l_owner, l_table;
    exit when l_cur%notfound;
    l_cols := null;
    open l_ccur for 'select column_name, data_type from dba_tab_columns'
                    || ' where owner = :o and table_name = :t order by column_id' using l_owner, l_table;
    loop
      fetch l_ccur into l_col, l_type;
      exit when l_ccur%notfound;
      l_cols := l_cols || case when l_cols is not null then ' || ''|'' || ' end
                || 'nvl(rawtohex(standard_hash('
                || col_expr(l_col, l_type, l_owner || '.' || l_table || '.' || l_col)
                || ', ''MD5'')), ''-'')';
    end loop;
    close l_ccur;
    execute immediate 'select count(*), nvl(sum(ora_hash(' || l_cols || ')), 0) from "' || l_owner || '"."' || l_table
                      || '" as of scn :s' into l_count, l_sum using l_scn;
    l_tables.put(l_owner || '.' || l_table, l_count || ':' || to_char(l_sum, 'TM9'));
  end loop;
  close l_cur;

  l_out.put('scn', to_char(l_scn, 'TM9'));
  l_out.put('tables', l_tables);
  l_out.put('users', rows_of(q'[select username || '|' || account_status || '|' || default_tablespace from dba_users
                                 where username like 'SVC\_%' escape '\']', 'username', 'order by 1'));
  l_out.put('system grants', rows_of(q'[select grantee || '|' || privilege from dba_sys_privs
                                         where grantee like 'SVC\_%' escape '\']', 'grantee', 'order by 1'));
  l_out.put('schema grants', rows_of(q'[select grantee || '|' || privilege || '|' || schema from dba_schema_privs
                                         where grantee like 'SVC\_%' escape '\']', 'grantee', 'order by 1'));
  l_out.put('object grants', rows_of(q'[select grantee || '|' || owner || '.' || table_name || '|' || privilege
                                         from dba_tab_privs
                                         where grantee like 'SVC\_%' escape '\' and owner like 'SVC\_%' escape '\']',
                                      'grantee', 'order by 1'));
  l_out.put('quotas', rows_of(q'[select username || '|' || tablespace_name || '|' || max_bytes from dba_ts_quotas
                                  where username like 'SVC\_%' escape '\']', 'username', 'order by 1'));
  l_out.put('objects', rows_of(q'[select owner || '|' || object_type || '|' || status || '|' || count(*) from dba_objects
                                   where owner like 'SVC\_%' escape '\']', 'owner', 'group by owner, object_type, status order by 1'));
  return l_out.to_clob;
end;
