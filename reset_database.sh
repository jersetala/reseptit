#!/usr/bin/env sh

# Utility for testing. Removes the database and makes a new one.

rm database.db
sqlite3 database.db < schema.sql
sqlite3 database.db < init.sql
