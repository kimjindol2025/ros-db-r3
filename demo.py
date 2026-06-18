#!/usr/bin/env python3
"""
End-to-end demo driver. Each subcommand is meant to be run as a SEPARATE
process so that "recovery" genuinely rebuilds state from disk, not memory.

  python3 demo.py insert     # fresh insert of 3 rows
  python3 demo.py update      # update one row
  python3 demo.py query       # filter query
  python3 demo.py snapshot    # take a snapshot (truncates log)
  python3 demo.py post        # write one more row after snapshot
  python3 demo.py recover     # new process: recover and dump everything
"""
import sys
from minidb import MiniDB

DATADIR = "./demo_data"


def cmd_insert():
    db = MiniDB(DATADIR)
    print("recover ->", db.recover())
    db.insert("u1", {"name": "alice", "age": 30})
    db.insert("u2", {"name": "bob", "age": 25})
    db.insert("u3", {"name": "carol", "age": 40})
    db.close()
    print("inserted u1,u2,u3")


def cmd_update():
    db = MiniDB(DATADIR)
    print("recover ->", db.recover())
    db.update("u2", {"name": "bob", "age": 26})
    db.close()
    print("updated u2.age -> 26")


def cmd_query():
    db = MiniDB(DATADIR)
    print("recover ->", db.recover())
    print("all rows:")
    for k, v in db.query():
        print("  ", k, v)
    print("filter age>=30:")
    for k, v in db.query(lambda k, v: v["age"] >= 30):
        print("  ", k, v)
    db.close()


def cmd_snapshot():
    db = MiniDB(DATADIR)
    print("recover ->", db.recover())
    print("snapshot ->", db.snapshot())
    db.close()


def cmd_post():
    db = MiniDB(DATADIR)
    print("recover ->", db.recover())
    db.insert("u4", {"name": "dave", "age": 22})
    db.close()
    print("inserted u4 (after snapshot)")


def cmd_recover():
    db = MiniDB(DATADIR)
    info = db.recover()
    print("recover ->", info)
    print("rebuilt state from disk:")
    for k, v in db.query():
        print("  ", k, v)
    db.close()


CMDS = {
    "insert": cmd_insert, "update": cmd_update, "query": cmd_query,
    "snapshot": cmd_snapshot, "post": cmd_post, "recover": cmd_recover,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in CMDS:
        print(__doc__)
        sys.exit(1)
    CMDS[sys.argv[1]]()
