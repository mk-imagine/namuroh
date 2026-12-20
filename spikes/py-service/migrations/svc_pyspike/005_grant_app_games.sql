-- Object grants by the owner, table by table, never a schema privilege
-- (ADR 0020's revision, #224), as svc_quakes/005 does.
grant select on games to svc_pyspike_app;
