import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .connection import connect


SQL_DIR = Path(__file__).resolve().parent
DATA_DIR = SQL_DIR.parent / "data"
SCHEMA_VERSION = 2
DATABASES = {
    "work": ("warehouse.sqlite3", ()),
    "demo-before-issue": ("demo-before-issue.sqlite3", ("demo_stock.sql",)),
    "demo": ("demo.sqlite3", ("demo_stock.sql", "demo_issue.sql")),
}


def upgrade_schema(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        return
    if version != 1:
        raise ValueError(f"Неподдерживаемая версия базы SQLite: {version}")
    migration = (SQL_DIR / "setup_schema.sql").read_text(encoding="utf-8")
    with connection:
        connection.executescript(f"BEGIN IMMEDIATE;\n{migration}\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;")


def create_database(path: Path, *, kind: str = "work") -> Path:
    """Build a database and publish it only if the destination does not exist."""
    _, seed_files = DATABASES[kind]
    path = path.absolute()
    if path.exists():
        raise FileExistsError(f"Database already exists: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)

    scripts = ["BEGIN IMMEDIATE;", (SQL_DIR / "schema.sql").read_text(encoding="utf-8"),
               (SQL_DIR / "setup_schema.sql").read_text(encoding="utf-8")]
    scripts.extend((SQL_DIR / name).read_text(encoding="utf-8") for name in seed_files)
    scripts.extend((f"PRAGMA user_version = {SCHEMA_VERSION};", "COMMIT;"))

    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / "new.sqlite3"
        temporary.touch()
        with closing(connect(temporary)) as connection:
            connection.executescript("\n".join(scripts))
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise sqlite3.IntegrityError("Foreign key check failed")
        # On Windows rename fails on an existing target. On POSIX use a non-replacing link.
        if os.name == "nt":
            temporary.rename(path)
        else:
            os.link(temporary, path)
    return path


def main():
    parser = argparse.ArgumentParser(description="Create a new warehouse SQLite database.")
    parser.add_argument("kind", choices=DATABASES)
    parser.add_argument("--path", type=Path, help="Path for a new database file")
    args = parser.parse_args()

    filename, _ = DATABASES[args.kind]
    try:
        path = create_database(args.path or DATA_DIR / filename, kind=args.kind)
    except (OSError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")
    print(f"Created {args.kind}: {path}")


if __name__ == "__main__":
    main()
