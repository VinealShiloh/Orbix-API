"""
OrbixAPI - User Models
SQLAlchemy models matching schema.sql exactly
"""

from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Text, ARRAY, BigInteger, TIMESTAMP
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import declarative_base, relationship
from datetime import datetime

Base = declarative_base()


class User(Base):
    """User model - matches schema.sql users table"""
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    email = Column(String(255), unique=True, nullable=False, index=True)
    is_active = Column(Boolean, default=True, index=True)
    is_admin = Column(Boolean, default=False)
    email_verified = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow)
    updated_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)
    last_login_at = Column(TIMESTAMP(timezone=True))
    
    # Relationships
    database_connections = relationship("UserDatabaseConnection", back_populates="user", cascade="all, delete-orphan")
    password_reset_tokens = relationship("PasswordResetToken", back_populates="user", cascade="all, delete-orphan")
    generated_apis = relationship("GeneratedAPI", back_populates="user", cascade="all, delete-orphan")
    user_apis = relationship("UserAPI", back_populates="user", cascade="all, delete-orphan")
    api_keys = relationship("APIKey", back_populates="user", cascade="all, delete-orphan")
    
    def __repr__(self):
        return f"<User(id={self.id}, username='{self.username}', email='{self.email}')>"


class UserDatabaseConnection(Base):
    """Database connection model - matches user_database_connections table"""
    __tablename__ = "user_database_connections"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Connection details
    connection_name = Column(String(255), nullable=False)
    db_type = Column(String(50), nullable=False, default='postgresql')
    host = Column(String(255), nullable=False)
    port = Column(Integer, nullable=False, default=5432)
    username = Column(String(255), nullable=False)
    encrypted_password = Column(Text, nullable=False)
    default_database = Column(String(255))
    
    # Flags
    is_default = Column(Boolean, default=False, index=True)
    is_active = Column(Boolean, default=True, index=True)
    
    # Connection health
    last_connected_at = Column(TIMESTAMP(timezone=True))
    last_connection_status = Column(String(50), default='unknown')
    last_error_message = Column(Text)
    connection_test_count = Column(Integer, default=0)
    
    # Metadata
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow)
    updated_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationship
    user = relationship("User", back_populates="database_connections")
    generated_apis = relationship("GeneratedAPI", back_populates="connection")
    
    def __repr__(self):
        return f"<UserDatabaseConnection(id={self.id}, name='{self.connection_name}')>"


class PasswordResetToken(Base):
    """Password reset token model - matches password_reset_tokens table"""
    __tablename__ = "password_reset_tokens"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(String(255), unique=True, nullable=False, index=True)
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False, index=True)
    used_at = Column(TIMESTAMP(timezone=True))
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow)
    
    # Relationship
    user = relationship("User", back_populates="password_reset_tokens")
    
    def __repr__(self):
        return f"<PasswordResetToken(id={self.id}, user_id={self.user_id})>"


class GeneratedAPI(Base):
    """Generated API model - matches generated_apis table"""
    __tablename__ = "generated_apis"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    connection_id = Column(Integer, ForeignKey("user_database_connections.id", ondelete="CASCADE"), nullable=False, index=True)

    # API configuration
    api_name = Column(String(255), nullable=False)
    schema_name = Column(String(255), nullable=False)
    table_name = Column(String(255), nullable=False)
    base_path = Column(String(255), nullable=False)
    enabled_methods = Column(ARRAY(Text), default=['GET'])
    auth_type = Column(String(50), default='none')

    # Lifecycle
    is_active = Column(Boolean, default=True, index=True)
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow)
    updated_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="generated_apis")
    connection = relationship("UserDatabaseConnection", back_populates="generated_apis")

    def __repr__(self):
        return f"<GeneratedAPI(id={self.id}, name='{self.api_name}', path='{self.base_path}')>"


class UserAPI(Base):
    """User API configuration model - matches user_apis table"""
    __tablename__ = "user_apis"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Database details
    db_name = Column(String(255), nullable=False)
    schema_name = Column(String(255), nullable=False)
    table_name = Column(String(255), nullable=False)

    # Table metadata
    primary_key = Column(ARRAY(Text), nullable=False)

    # API configuration
    permissions = Column(String(20), default='read')
    allowed_methods = Column(ARRAY(Text), default=['GET'])
    allowed_columns = Column(ARRAY(Text))
    row_filter = Column(JSONB)

    # Rate limiting
    rate_limit_per_minute = Column(Integer, default=100)
    rate_limit_per_hour = Column(Integer, default=5000)

    # Lifecycle
    expires_at = Column(TIMESTAMP(timezone=True), index=True)
    is_active = Column(Boolean, default=True, index=True)
    expired_at = Column(TIMESTAMP(timezone=True))

    # Usage tracking
    request_count = Column(BigInteger, default=0)
    last_accessed_at = Column(TIMESTAMP(timezone=True))

    # Webhook (future)
    webhook_url = Column(Text)
    webhook_events = Column(ARRAY(Text))
    webhook_secret = Column(String(255))

    # Metadata
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow)
    updated_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="user_apis")
    api_logs = relationship("APILog", back_populates="user_api")

    def __repr__(self):
        return f"<UserAPI(id={self.id}, table='{self.schema_name}.{self.table_name}')>"


class APIKey(Base):
    """API key model - matches api_keys table"""
    __tablename__ = "api_keys"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Key details
    key_hash = Column(String(255), unique=True, nullable=False, index=True)
    key_prefix = Column(String(20), nullable=False, index=True)
    name = Column(String(255))
    
    # Scope
    scopes = Column(ARRAY(Text))
    
    # Rate limiting
    rate_limit_per_minute = Column(Integer, default=100)
    rate_limit_per_hour = Column(Integer, default=5000)
    
    # Lifecycle
    expires_at = Column(TIMESTAMP(timezone=True), index=True)
    is_active = Column(Boolean, default=True, index=True)
    
    # Usage
    last_used_at = Column(TIMESTAMP(timezone=True))
    last_used_ip = Column(INET)
    usage_count = Column(BigInteger, default=0)
    
    # Metadata
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow)
    revoked_at = Column(TIMESTAMP(timezone=True))
    revoked_reason = Column(Text)
    
    # Relationship
    user = relationship("User", back_populates="api_keys")
    api_logs = relationship("APILog", back_populates="api_key")
    
    def __repr__(self):
        return f"<APIKey(id={self.id}, prefix='{self.key_prefix}')>"


class APILog(Base):
    """API log model - matches api_logs table"""
    __tablename__ = "api_logs"
    
    id = Column(BigInteger, primary_key=True, index=True)
    
    # Request identification
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), index=True)
    api_id = Column(Integer, ForeignKey("user_apis.id", ondelete="SET NULL"), index=True)
    api_key_id = Column(Integer, ForeignKey("api_keys.id", ondelete="SET NULL"))
    
    # Request details
    method = Column(String(10), nullable=False, index=True)
    path = Column(Text, nullable=False)
    query_params = Column(JSONB)
    request_body = Column(JSONB)
    
    # Response details
    status_code = Column(Integer, nullable=False, index=True)
    response_time_ms = Column(Integer)
    response_size_bytes = Column(Integer)
    error_message = Column(Text)
    
    # Client info
    ip_address = Column(INET)
    user_agent = Column(Text)
    
    # Timestamp
    timestamp = Column(TIMESTAMP(timezone=True), default=datetime.utcnow, index=True)
    
    # Relationships
    user_api = relationship("UserAPI", back_populates="api_logs")
    api_key = relationship("APIKey", back_populates="api_logs")
    
    def __repr__(self):
        return f"<APILog(id={self.id}, method='{self.method}', status={self.status_code})>"


class TableMetadataCache(Base):
    """Cached table metadata from user databases - matches table_metadata_cache table"""
    __tablename__ = "table_metadata_cache"

    id = Column(Integer, primary_key=True, index=True)
    connection_id = Column(Integer, ForeignKey("user_database_connections.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    schema_name = Column(String(255), nullable=False)
    table_name = Column(String(255), nullable=False)

    # Cached metadata
    column_count = Column(Integer)
    row_count = Column(BigInteger)
    size_bytes = Column(BigInteger)
    size_formatted = Column(String(50))
    index_count = Column(Integer)
    fk_count = Column(Integer)
    primary_key = Column(ARRAY(Text))
    columns = Column(JSONB)
    indexes = Column(JSONB)
    foreign_keys = Column(JSONB)

    # Timestamps
    scanned_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow)
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.utcnow)

    def __repr__(self):
        return f"<TableMetadataCache(id={self.id}, table='{self.schema_name}.{self.table_name}')>"