"""Verify a Windows Calibre snapshot with the trusted Calibre runtime."""

import sys

from calibre.db.backend import Connection


connection = Connection(sys.argv[-1])
try:
    rows = list(connection.execute("PRAGMA integrity_check"))
finally:
    connection.close()
sys.exit(0 if rows == [("ok",)] else 1)
