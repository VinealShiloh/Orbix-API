"""
OrbixAPI - Documentation Routes
API documentation and guides
"""

import traceback

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from app.middleware.session import require_auth

router = APIRouter()
from app.core.templates import templates


@router.get("/", response_class=HTMLResponse)
async def docs_page(request: Request):
    """Display documentation page"""
    try:
        user = require_auth(request)

        return templates.TemplateResponse(
            "docs/index.html",
            {"request": request, "user": user}
        )

    except HTTPException:
        return RedirectResponse(url="/auth/login", status_code=302)
    except Exception:
        traceback.print_exc()
        raise
