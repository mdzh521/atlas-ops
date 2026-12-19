CREATE FUNCTION event_notice() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  CASE TG_TABLE_NAME
    WHEN 'change_orders' THEN
      INSERT INTO notices(at,kind,target,state) VALUES(coalesce(NEW.reviewed,NEW.created),'change',NEW.asset,NEW.state);
    WHEN 'run_schedules' THEN
      INSERT INTO notices(at,kind,target,state) VALUES(NEW.last,'schedule',NEW.id,NEW.outcome);
    WHEN 'runs' THEN
      INSERT INTO notices(at,kind,target,state) VALUES(extract(epoch FROM clock_timestamp()),'run',NEW.id,NEW.state);
    WHEN 'jobs' THEN
      INSERT INTO notices(at,kind,target,state) VALUES(extract(epoch FROM clock_timestamp()),'task',NEW.asset,NEW.state);
    WHEN 'probes' THEN
      INSERT INTO notices(at,kind,target,state) VALUES(NEW.updated,NEW.kind,NEW.asset,NEW.state);
  END CASE;
  RETURN NEW;
END $$;
CREATE TRIGGER notify_order AFTER INSERT ON change_orders FOR EACH ROW EXECUTE FUNCTION event_notice();
CREATE TRIGGER notify_review AFTER UPDATE OF state ON change_orders FOR EACH ROW
  WHEN (NEW.state<>OLD.state) EXECUTE FUNCTION event_notice();
CREATE TRIGGER notify_schedule AFTER UPDATE OF outcome ON run_schedules FOR EACH ROW
  WHEN (NEW.outcome IN ('skipped','blocked') AND (NEW.outcome<>OLD.outcome OR NEW.outcome='blocked')) EXECUTE FUNCTION event_notice();
CREATE TRIGGER notify_run AFTER UPDATE OF state ON runs FOR EACH ROW
  WHEN (NEW.state<>OLD.state AND NEW.state NOT IN ('running','stopping')) EXECUTE FUNCTION event_notice();
CREATE TRIGGER notify_job AFTER UPDATE OF state ON jobs FOR EACH ROW
  WHEN (NEW.state='failed' AND OLD.state!='failed') EXECUTE FUNCTION event_notice();
CREATE TRIGGER notify_probe AFTER UPDATE OF state ON probes FOR EACH ROW
  WHEN (NEW.state IN ('failed','alert') AND OLD.state!=NEW.state) EXECUTE FUNCTION event_notice();
CREATE FUNCTION expire_notices() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  DELETE FROM notices WHERE at<extract(epoch FROM clock_timestamp())-2592000;
  RETURN NEW;
END $$;
CREATE TRIGGER expire_notices AFTER INSERT ON notices FOR EACH ROW WHEN (NEW.seq%100=0) EXECUTE FUNCTION expire_notices();
CREATE FUNCTION purge_ticket() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  DELETE FROM ticket_events WHERE incident=OLD.id;
  RETURN OLD;
END $$;
CREATE TRIGGER purge_ticket AFTER DELETE ON incidents FOR EACH ROW EXECUTE FUNCTION purge_ticket();

