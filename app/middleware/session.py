# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Session Middleware
Handle session management for requests
"""

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from app.services.auth_service import AuthService
from app.core.config import settings

# Single source of truth for session cookie name.
# __Host- prefix requires: Secure=True, no Domain attribute, Path=/.
# It binds the cookie to the exact host (no subdomain leakage) — production only
# because __Host- cookies are rejected over plain HTTP.
SESSION_COOKIE_NAME = "__Host-session" if settings.is_production() else "session_token"


class SessionMiddleware(BaseHTTPMiddleware):
    """Middleware to handle user sessions"""
    
    async def dispatch(self, request: Request, call_next):
        """
        Process each request to validate and attach session
        
        Args:
            request: Incoming request
            call_next: Next middleware or route handler
        
        Returns:
            Response from next handler
        """
        # Initialize session dictionary on request
        request.state.user = None
        
        # Get session token from cookie
        session_token = request.cookies.get(SESSION_COOKIE_NAME)

        if session_token:
            user_agent = request.headers.get("user-agent", "")
            user_info = AuthService.validate_session(session_token, user_agent=user_agent)

            if user_info:
                request.state.user = user_info
        
        # Process request
        response = await call_next(request)
        
        return response


def get_current_user(request: Request):
    """
    Get current logged-in user from request
    
    Args:
        request: FastAPI request object
    
    Returns:
        User info dictionary or None
    """
    return getattr(request.state, "user", None)


def require_auth(request: Request):
    """
    Require authentication for a route

    Args:
        request: FastAPI request object

    Raises:
        HTTPException: If user not authenticated

    Returns:
        User info dictionary
    """
    from fastapi import HTTPException, status

    user = get_current_user(request)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required"
        )

    return user


def require_admin(request: Request):
    """
    Require admin privileges for a route.
    Returns 404 (not 403) intentionally — admin routes are not advertised
    to regular users, so we reveal nothing about their existence.

    Args:
        request: FastAPI request object

    Raises:
        HTTPException 404: If user is not authenticated or not an admin

    Returns:
        User info dictionary (is_admin == True)
    """
    from fastapi import HTTPException

    user = get_current_user(request)

    # Treat missing session and non-admin the same — both get 404
    if not user or not user.get("is_admin"):
        raise HTTPException(status_code=404, detail="Not found")

    return user