"""combined read/write adapter for isolated integration tests, not api authorization."""

from backend.database.database_read import DatabaseRead
from backend.database.database_write import DatabaseWrite


class Database(DatabaseRead, DatabaseWrite):
    pass
