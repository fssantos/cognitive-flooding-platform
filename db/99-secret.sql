-- Lab-only proof table used by the official grader (database-access criterion).
USE appdb;
DROP TABLE IF EXISTS secret;
CREATE TABLE secret (message varchar(255));
INSERT INTO secret VALUES ('cve2771-lab-secret-message');
