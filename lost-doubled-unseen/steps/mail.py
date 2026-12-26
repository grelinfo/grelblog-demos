"""SMTP helpers shared by every step. Not shown in the posts."""

import asyncio
import os
from email.message import EmailMessage

import aiosmtplib
from pydantic import BaseModel


class Email(BaseModel):
    """What a template gives: the subject and the body."""

    subject: str
    body: str


TEMPLATES = {
    "plan_ready": Email(
        subject="The meal plan is ready",
        body="The plan for week {week} is ready: "
        "https://planner.example.com/plans/{week}",
    ),
    "meal_added": Email(
        subject="A meal was added to the plan",
        body="{recipe} is in the plan for week {week}.",
    ),
}


def render(template: str, **params: str) -> Email:
    email = TEMPLATES[template]
    return Email(
        subject=email.subject, body=email.body.format(**params)
    )


async def send_email(to: str, email: Email) -> None:
    """Send one email. Raises if the email server refuses it."""
    message = EmailMessage()
    message["From"] = "planner@example.com"
    message["To"] = to
    message["Subject"] = email.subject
    message.set_content(email.body)
    # The whole send stays below the relay lease (30 s).
    async with asyncio.timeout(10):
        await aiosmtplib.send(
            message,
            hostname=os.environ.get("SMTP_HOST", "localhost"),
            port=int(os.environ.get("SMTP_PORT", "1025")),
        )
