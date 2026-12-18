-- Runs once, when the Postgres volume is first created.
CREATE DATABASE tradexa_test OWNER tradexa;
\connect tradexa
CREATE EXTENSION IF NOT EXISTS citext;
\connect tradexa_test
CREATE EXTENSION IF NOT EXISTS citext;
