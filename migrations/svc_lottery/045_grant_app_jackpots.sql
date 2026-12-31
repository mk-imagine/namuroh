-- The job adds a draw's jackpot and corrects it until the draw; none is ever
-- deleted. SELECT, not READ: with sql92_security on, Oracle refuses a MERGE,
-- or an UPDATE by key, without it. An object grant, as 008 says why.
grant select, insert, update on jackpots to svc_lottery_app;
