from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from config import settings

engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {},
    echo=False,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    from models.blogger import Blogger
    from models.blogger_content_dna import BloggerContentDNA
    from models.source_video import SourceVideo
    from models.generated_script import GeneratedScript
    from models.generated_video import GeneratedVideo
    from models.user_profile import UserProfile
    from models.factory import FactoryConfig, FactoryRun, FactoryItem, FactoryEvent, FactoryPublication, FactoryRelease
    Base.metadata.create_all(bind=engine)
    _ensure_user_profile_columns()
    _ensure_factory_columns()


def _ensure_factory_columns():
    if "sqlite" not in settings.DATABASE_URL:
        return
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(factory_config)").fetchall()}
        if "target_duration_seconds" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN target_duration_seconds INTEGER NOT NULL DEFAULT 150")
        if "auto_publish_xiaohongshu" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN auto_publish_xiaohongshu BOOLEAN NOT NULL DEFAULT 0")
        if "visual_style" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN visual_style VARCHAR(30) NOT NULL DEFAULT 'tech_montage'")
        if "publish_enabled" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN publish_enabled BOOLEAN NOT NULL DEFAULT 0")
        if "manual_delivery_enabled" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN manual_delivery_enabled BOOLEAN NOT NULL DEFAULT 1")
        if "publish_times" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN publish_times JSON NOT NULL DEFAULT '[\"17:00\",\"20:00\",\"22:00\"]'")
        if "publish_start_at" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN publish_start_at DATETIME")
        if "publish_jitter_seconds" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN publish_jitter_seconds INTEGER NOT NULL DEFAULT 900")
        if "production_on_release_clock" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN production_on_release_clock BOOLEAN NOT NULL DEFAULT 0")
        if "owner_request_only" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN owner_request_only BOOLEAN NOT NULL DEFAULT 0")
        if "daily_fallback_enabled" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN daily_fallback_enabled BOOLEAN NOT NULL DEFAULT 0")
        if "daily_fallback_time" not in existing:
            conn.exec_driver_sql("ALTER TABLE factory_config ADD COLUMN daily_fallback_time VARCHAR(5) NOT NULL DEFAULT '06:00'")
        releases = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(factory_releases)").fetchall()}
        if "nominal_at" not in releases:
            conn.exec_driver_sql("ALTER TABLE factory_releases ADD COLUMN nominal_at DATETIME")
            conn.exec_driver_sql("UPDATE factory_releases SET nominal_at = due_at")
        if "jitter_seconds" not in releases:
            conn.exec_driver_sql("ALTER TABLE factory_releases ADD COLUMN jitter_seconds INTEGER")
        conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS ix_factory_releases_nominal_at ON factory_releases (nominal_at)")


def _ensure_user_profile_columns():
    if "sqlite" not in settings.DATABASE_URL:
        return
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(user_profile)").fetchall()}
        if "voice_clone_sample_path" not in existing:
            conn.exec_driver_sql("ALTER TABLE user_profile ADD COLUMN voice_clone_sample_path VARCHAR(1024)")
        if "voice_clone_samples" not in existing:
            conn.exec_driver_sql("ALTER TABLE user_profile ADD COLUMN voice_clone_samples JSON")
        if "voice_clone_enabled" not in existing:
            conn.exec_driver_sql("ALTER TABLE user_profile ADD COLUMN voice_clone_enabled VARCHAR(20) DEFAULT 'false'")
