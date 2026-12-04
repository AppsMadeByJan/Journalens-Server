"""Shared slowapi Limiter instance — its own module so both app/main.py
(registers the exception handler + middleware) and routers can import it
without a circular import."""
from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)
