from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings

settings = get_settings()

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# 新版本可能向已有 PG 枚举类型追加取值（如 user_role 增加 case_manager 等）。
# create_all 不会修改已存在的枚举类型，因此在建表后幂等补值。
_PG_ENUM_VALUES: dict[str, list[str]] = {
    "user_role": [
        "reporter",
        "surveyor",
        "adjuster",
        "pay_officer",
        "case_manager",
        "co_owner",
        "trustee",
    ],
}


def ensure_pg_enum_values() -> None:
    # 全新库时枚举类型由 create_all 按最新定义创建；此处仅为旧库 ALTER 补值。
    # ADD VALUE 必须在自动提交隔离级别下执行，不能放在事务块中。
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        existing_types = {
            row[0]
            for row in conn.execute(text("SELECT t.typname FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public'"))
        }
        for type_name, values in _PG_ENUM_VALUES.items():
            if type_name not in existing_types:
                continue
            for value in values:
                # ALTER TYPE ... ADD VALUE 不支持绑定参数；value 来自上方硬编码白名单，安全内联。
                literal = "'" + value.replace("'", "''") + "'"
                conn.execute(text(f"ALTER TYPE {type_name} ADD VALUE IF NOT EXISTS {literal}"))
