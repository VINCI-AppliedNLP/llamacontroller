"""
Authentication service
"""
from sqlalchemy.orm import Session
from typing import Optional
from fastapi import HTTPException, status
import json

from llamacontroller.db import crud
from llamacontroller.db.models import User, APIToken
from llamacontroller.auth.utils import hash_password, verify_password
from llamacontroller.models.auth import LoginResponse, UserResponse, SessionInfo

def _load_auth_settings() -> dict:
    """Read session/lockout settings from the loaded auth config, if any."""
    from llamacontroller.api import dependencies

    manager = dependencies._config_manager
    config = getattr(manager, "_config", None)
    if config is None:
        return {}
    auth = config.auth
    return {
        "session_timeout": auth.session_timeout,
        "max_login_attempts": auth.max_login_attempts,
        "lockout_duration": auth.lockout_duration,
    }


class AuthService:
    """Authentication service class"""
    
    def __init__(
        self,
        db: Session,
        session_timeout: Optional[int] = None,
        max_login_attempts: Optional[int] = None,
        lockout_duration: Optional[int] = None,
    ):
        """
        Initialize authentication service
        
        Unset settings come from the loaded auth-config (authentication section),
        falling back to built-in defaults when configuration is not loaded.
        
        Args:
            db: Database session
            session_timeout: Session timeout in seconds
            max_login_attempts: Failed attempts before the account is locked
            lockout_duration: Lockout duration in seconds
        """
        settings = _load_auth_settings()
        self.db = db
        self.session_timeout = (
            session_timeout if session_timeout is not None else settings.get("session_timeout", 3600)
        )
        self.max_login_attempts = (
            max_login_attempts if max_login_attempts is not None else settings.get("max_login_attempts", 5)
        )
        self.lockout_duration = (
            lockout_duration if lockout_duration is not None else settings.get("lockout_duration", 300)
        )
    
    def authenticate_user(
        self,
        username: str,
        password: str,
        ip_address: Optional[str] = None
    ) -> tuple[bool, Optional[str], Optional[User]]:
        """
        Authenticate user
        
        Args:
            username: Username
            password: Password
            ip_address: IP address
        
        Returns:
            tuple[bool, Optional[str], Optional[User]]: (Success?, Error message?, User object?)
        """
        # Find user
        user = crud.get_user_by_username(self.db, username)
        
        # Record audit log audit log
        crud.create_audit_log(
            self.db,
            action="login_attempt",
            success=False,  # Assume failure first, will create new record if successful
            user_id=user.id if user else None,
            ip_address=ip_address
        )
        
        # User doesn't exist
        if user is None:
            return False, "Incorrect username or password", None
        
        # Check if user is active
        if not user.is_active:
            return False, "Account is disabled", None
        
        # Check if user is locked
        if user.is_locked():
            return False, f"Account is locked, please try again later", None
        
        # An expired lockout starts a fresh failure count
        if user.locked_until is not None:
            crud.reset_failed_login(self.db, user)
        
        # Verify password
        if not verify_password(password, user.password_hash):
            # Increment failure count
            crud.increment_failed_login(
                self.db,
                user,
                lockout_duration=self.lockout_duration,
                max_attempts=self.max_login_attempts,
            )
            return False, "Incorrect username or password", None
        
        # Authentication successful, reset failure count
        crud.reset_failed_login(self.db, user)
        
        return True, None, user
    
    def create_session(
        self,
        user: User,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None
    ) -> LoginResponse:
        """
        Create session
        
        Args:
            user: User object
            ip_address: IP address
            user_agent: User-Agent
        
        Returns:
            LoginResponse: Login response
        """
        # Create sessionte session
        session = crud.create_session(
            self.db,
            user_id=user.id,
            timeout_seconds=self.session_timeout,
            ip_address=ip_address,
            user_agent=user_agent
        )
        
        # Record successful login
        crud.create_audit_log(
            self.db,
            action="login",
            success=True,
            user_id=user.id,
            ip_address=ip_address,
            details=json.dumps({"user_agent": user_agent})
        )
        
        # Build response
        return LoginResponse(
            user=UserResponse.from_orm(user),
            session_id=session.session_id,
            expires_at=session.expires_at
        )
    
    def verify_session(self, session_id: str) -> Optional[User]:
        """
        Verify session
        
        Args:
            session_id: Session ID
        
        Returns:
            User if session is valid, otherwise None
        """
        session = crud.verify_session(self.db, session_id)
        
        if session is None:
            return None
        
        # Get user
        user = crud.get_user_by_id(self.db, session.user_id)
        
        # Check if user is active
        if user is None or not user.is_active:
            return None
        
        return user
    
    def logout(self, session_id: str, ip_address: Optional[str] = None) -> bool:
        """
        Logout (delete session)
        
        Args:
            session_id: Session ID
            ip_address: IP address
        
        Returns:
            bool: Whether successful
        """
        session = crud.get_session_by_id(self.db, session_id)
        
        if session is None:
            return False
        
        # Record logout
        crud.create_audit_log(
            self.db,
            action="logout",
            success=True,
            user_id=session.user_id,
            ip_address=ip_address
        )
        
        # Delete session
        crud.delete_session(self.db, session)
        
        return True
    
    def verify_api_token(self, raw_token: str) -> Optional[User]:
        """
        Verify API token
        
        Args:
            raw_token: Raw token string
        
        Returns:
            User if token is valid, otherwise None
        """
        token = crud.verify_api_token(self.db, raw_token)
        
        if token is None:
            return None
        
        # Get user
        user = crud.get_user_by_id(self.db, token.user_id)
        
        # Check if user is active
        if user is None or not user.is_active:
            return None
        
        return user
    
    def change_password(
        self,
        user: User,
        old_password: str,
        new_password: str,
        ip_address: Optional[str] = None
    ) -> tuple[bool, Optional[str]]:
        """
        Change password
        
        Args:
            user: User object
            old_password: Old password
            new_password: New password
            ip_address: IP address
        
        Returns:
            tuple[bool, Optional[str]]: (Success?, Error message?)
        """
        # Verify old password
        if not verify_password(old_password, user.password_hash):
            crud.create_audit_log(
                self.db,
                action="change_password",
                success=False,
                user_id=user.id,
                ip_address=ip_address,
                details="Incorrect old password"
            )
            return False, "Incorrect old password"
        
        # Hash new password
        new_password_hash = hash_password(new_password)
        
        # Update password
        user.password_hash = new_password_hash
        crud.update_user(self.db, user)
        
        # Record audit log
        crud.create_audit_log(
            self.db,
            action="change_password",
            success=True,
            user_id=user.id,
            ip_address=ip_address
        )
        
        return True, None
    
    def create_user(
        self,
        username: str,
        password: str,
        role: str = "user",
        created_by_user_id: Optional[int] = None,
        ip_address: Optional[str] = None
    ) -> User:
        """
        Create user
        
        Args:
            username: Username
            password: Password
            role: Role
            created_by_user_id: Creator user ID
            ip_address: IP address
        
        Returns:
            User: New user object
        """
        # Check if username already exists
        existing_user = crud.get_user_by_username(self.db, username)
        if existing_user is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Username already exists"
            )
        
        # Hash password
        password_hash = hash_password(password)
        
        # Create user
        user = crud.create_user(self.db, username, password_hash, role)
        
        # Record audit log
        crud.create_audit_log(
            self.db,
            action="create_user",
            success=True,
            user_id=created_by_user_id,
            resource=str(user.id),
            ip_address=ip_address,
            details=json.dumps({"username": username, "role": role})
        )
        
        return user
