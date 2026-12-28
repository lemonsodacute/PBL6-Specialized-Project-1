from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
import logging
import smtplib
import ssl

from app.core.config import settings

logger = logging.getLogger('app.email')
logger.setLevel(logging.INFO)

class EmailSender(ABC):
    @abstractmethod
    def send(self, to: str, subject: str, body: str) -> None:
        raise NotImplementedError

class ConsoleEmailSender(EmailSender):
    def send(self, to: str, subject: str, body: str) -> None:
        logger.info('Email delivery is not configured; message not sent (recipient and content withheld).')

# Requests and exam monitoring never wait for the mail server.
_outbox = ThreadPoolExecutor(max_workers=2, thread_name_prefix='email')

class SmtpEmailSender(EmailSender):
    def send(self, to: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message['From'] = settings.SMTP_FROM
        message['To'] = to
        message['Subject'] = ' '.join(subject.split())
        message.set_content(body)
        _outbox.submit(self._deliver, message)

    @staticmethod
    def _deliver(message: EmailMessage) -> None:
        try:
            context = ssl.create_default_context()
            if settings.SMTP_SECURITY == 'ssl':
                connection = smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20, context=context)
            else:
                connection = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20)
            with connection as server:
                if settings.SMTP_SECURITY == 'starttls':
                    server.starttls(context=context)
                if settings.SMTP_USERNAME:
                    server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                server.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            # Never log the recipient, the content or the credentials.
            logger.error('email_delivery_failed (%s)', type(exc).__name__)

def get_email_sender() -> EmailSender:
    provider = settings.EMAIL_PROVIDER.strip().lower()
    if provider == 'console':
        return ConsoleEmailSender()
    if provider == 'smtp':
        return SmtpEmailSender()
    raise ValueError(f'Unsupported EMAIL_PROVIDER: {settings.EMAIL_PROVIDER}')
