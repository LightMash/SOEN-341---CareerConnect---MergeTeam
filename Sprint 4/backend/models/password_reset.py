"""
Owner: Password reset feature (US-14)
One row per reset code sent, only a bcrypt hash of the code is stored, and the code expires in 15m.
"""

import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String

from database import Base


class PasswordResetCode(Base):
    __tablename__ = "password_reset_codes"

    id = Column(Integer, primary_key=True, index=True)

    # Deleting a user deletes their reset codes
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
        )

    # bcrypt hash of the code
    code_hash = Column(String(200), nullable=False)

    # Created now
    # Expires in now + 15 minutes (RESET_CODE_TTL_MINUTES)
    created_at = Column(DateTime, default=datetime.datetime.utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False)

    # Wrong guesses limited to 5
    attempts = Column(Integer, default=0, nullable=False)

    # If the code was used, it is marked and can't be re-used
    used = Column(Boolean, default=False, nullable=False)
