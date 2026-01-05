import discord
from telegram.ext import ApplicationBuilder
import logging
import requests
from datetime import datetime
import re
import os
from typing import Dict, Optional, Any, TypedDict
from dotenv import load_dotenv
import signal
import sys
import asyncio
from dataclasses import dataclass

# Ensure data directory exists
DATA_DIR = 'data'
os.makedirs(DATA_DIR, exist_ok=True)

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(DATA_DIR, 'mmf_bot.log'))
    ]
)
logger = logging.getLogger(__name__)

class TelegramInfo(TypedDict):
    chat_id: int
    thread_id: int

class Config:
    """Configuration management for the bot."""
    def __init__(self):
        # Load environment variables
        load_dotenv()
        
        # Get tokens and webhook URL from environment variables
        self.discord_token = os.getenv('DISCORD_TOKEN')
        self.telegram_token = os.getenv('PORTALMMF_TOKEN')
        self.webhook_url = os.getenv('DISCORD_WEBHOOK_URL')
        
        # Validate configuration
        self._validate_config()
        
        # Channel mapping configuration
        self.discord_channel_to_telegram: Dict[int, TelegramInfo] = {
            1277143062312911034: {'chat_id': -1002269254125, 'thread_id': 21},  # 📰┃head-line
            1277145745711169608: {'chat_id': -1002269254125, 'thread_id': 2},   # 💎┃market-information
            1277144215595520000: {'chat_id': -1002269254125, 'thread_id': 5},   # 💵┃forex-signal
            1281074310580146206: {'chat_id': -1002269254125, 'thread_id': 4},   # 🧈┃commodity-signal
            1294634162317164555: {'chat_id': -1002269254125, 'thread_id': 52},  # 📝┃market-outlook
        }

    def _validate_config(self):
        """Validate that all required configuration is present."""
        if not self.discord_token:
            raise ValueError("Discord token not found in environment variables")
        if not self.telegram_token:
            raise ValueError("Telegram token not found in environment variables")
        if not self.webhook_url:
            raise ValueError("Discord webhook URL not found in environment variables")

@dataclass
class WebhookMessage:
    """Data class for webhook message formatting."""
    content: str
    title: str = "Log Aktivitas"
    color: int = 5814783

    def to_dict(self) -> Dict[str, Any]:
        """Convert the message to Discord webhook format."""
        return {
            "embeds": [{
                "title": self.title,
                "description": self.content,
                "color": self.color,
                "timestamp": datetime.now().isoformat()
            }]
        }

class MessageForwarder:
    """Main class for handling message forwarding between Discord and Telegram."""
    
    def __init__(self):
        """Initialize the message forwarder with configuration and clients."""
        self.config = Config()
        self.message_map: Dict[int, int] = {}  # Discord message ID to Telegram message ID mapping
        
        # Setup Discord client
        intents = discord.Intents.default()
        intents.message_content = True
        self.discord_client = discord.Client(intents=intents)
        
        # Setup Telegram application
        self.telegram_app = ApplicationBuilder().token(self.config.telegram_token).build()
        
        # Setup event handlers
        self.setup_discord_events()
        self.setup_signal_handlers()

    def setup_signal_handlers(self):
        """Setup handlers for graceful shutdown."""
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, self._handle_shutdown)

    def _handle_shutdown(self, signum, frame):
        """Handle graceful shutdown of the bot."""
        logger.info("Received shutdown signal. Cleaning up...")
        asyncio.create_task(self._cleanup())

    async def _cleanup(self):
        """Cleanup resources before shutdown."""
        try:
            await self.discord_client.close()
            await self.telegram_app.stop()
            await self.telegram_app.shutdown()
            logger.info("Cleanup completed. Shutting down...")
            sys.exit(0)
        except Exception as e:
            logger.error(f"Error during cleanup: {e}")
            sys.exit(1)

    @staticmethod
    def remove_mentions(text: str) -> str:
        """Remove Discord mentions from text."""
        text = re.sub(r'<@!?&?\d+>', '', text)
        text = re.sub(r'@(everyone|here)', '', text)
        return text.strip()

    async def send_to_webhook(self, message: WebhookMessage):
        """Send a message to Discord webhook."""
        try:
            response = requests.post(
                self.config.webhook_url,
                json=message.to_dict(),
                timeout=10
            )
            if response.status_code == 204:
                logger.info("[Webhook] Log berhasil dikirim ke Discord")
            else:
                logger.error(f"[Webhook] Gagal mengirim log ke Discord: {response.status_code}, {response.text}")
        except requests.exceptions.RequestException as e:
            logger.error(f"[Webhook] Terjadi kesalahan dalam request: {e}")
        except Exception as e:
            logger.error(f"[Webhook] Terjadi kesalahan tidak terduga: {e}")

    def setup_discord_events(self):
        """Setup Discord event handlers."""
        @self.discord_client.event
        async def on_ready():
            logger.info(f"[Discord] Bot berhasil terhubung sebagai {self.discord_client.user}")
            await self.send_to_webhook(WebhookMessage(
                f"Bot berhasil online sebagai {self.discord_client.user}",
                title="Bot Status",
                color=3066993
            ))

        @self.discord_client.event
        async def on_message(message):
            await self.handle_discord_message(message)

        @self.discord_client.event
        async def on_message_edit(before, after):
            await self.handle_message_edit(before, after)

    async def handle_discord_message(self, message: discord.Message):
        """Handle incoming Discord messages."""
        if message.author == self.discord_client.user:
            return

        logger.info(f"[Discord] Pesan diterima dari channel ID={message.channel.id}, content={message.content}")

        if message.channel.id in self.config.discord_channel_to_telegram:
            await self.forward_message_to_telegram(message)

    async def forward_message_to_telegram(self, message: discord.Message):
        """Forward a Discord message to Telegram."""
        telegram_info = self.config.discord_channel_to_telegram[message.channel.id]
        
        try:
            # Forward text content if present
            if message.content.strip():
                cleaned_content = self.remove_mentions(message.content)
                sent_message = await self.telegram_app.bot.send_message(
                    chat_id=telegram_info['chat_id'],
                    text=cleaned_content,
                    message_thread_id=telegram_info['thread_id']
                )
                self.message_map[message.id] = sent_message.message_id
                logger.info(f"[Telegram] Pesan berhasil diteruskan ke thread {telegram_info['thread_id']}")

            # Forward attachments if present
            if message.attachments:
                for attachment in message.attachments:
                    sent_message = await self.telegram_app.bot.send_photo(
                        chat_id=telegram_info['chat_id'],
                        photo=attachment.url,
                        caption=self.remove_mentions(message.content) if message.content else None,
                        message_thread_id=telegram_info['thread_id']
                    )
                    self.message_map[message.id] = sent_message.message_id
                    logger.info(f"[Telegram] Lampiran berhasil diteruskan")

            await self.send_to_webhook(WebhookMessage(
                f"Pesan diteruskan dari Discord ke Telegram",
                title="Pesan Terkirim"
            ))

        except Exception as e:
            error_msg = f"Gagal meneruskan pesan: {str(e)}"
            logger.error(f"[Telegram] {error_msg}")
            await self.send_to_webhook(WebhookMessage(
                error_msg,
                title="Error",
                color=15158332
            ))

    async def handle_message_edit(self, before: discord.Message, after: discord.Message):
        """Handle edited Discord messages."""
        if after.author == self.discord_client.user:
            return

        logger.info(f"[Discord] Pesan diedit di channel ID={after.channel.id}")

        if after.channel.id in self.config.discord_channel_to_telegram and after.id in self.message_map:
            await self.update_telegram_message(before, after)

    async def update_telegram_message(self, before: discord.Message, after: discord.Message):
        """Update a message in Telegram after it was edited in Discord."""
        telegram_info = self.config.discord_channel_to_telegram[after.channel.id]
        telegram_message_id = self.message_map[after.id]

        try:
            # Delete old message
            await self.telegram_app.bot.delete_message(
                chat_id=telegram_info['chat_id'],
                message_id=telegram_message_id
            )

            # Send new message
            cleaned_content = self.remove_mentions(after.content)
            sent_message = await self.telegram_app.bot.send_message(
                chat_id=telegram_info['chat_id'],
                text=cleaned_content,
                message_thread_id=telegram_info['thread_id']
            )
            
            # Update message mapping
            self.message_map[after.id] = sent_message.message_id
            
            await self.send_to_webhook(WebhookMessage(
                "Pesan berhasil diperbarui di Telegram",
                title="Pesan Diedit"
            ))

        except Exception as e:
            error_msg = f"Gagal memperbarui pesan: {str(e)}"
            logger.error(f"[Telegram] {error_msg}")
            await self.send_to_webhook(WebhookMessage(
                error_msg,
                title="Error",
                color=15158332
            ))

    async def run(self):
        """Run the bot."""
        try:
            async with self.telegram_app:
                await self.discord_client.start(self.config.discord_token)
        except Exception as e:
            logger.error(f"Error running bot: {e}")
            sys.exit(1)

if __name__ == '__main__':
    forwarder = MessageForwarder()
    asyncio.run(forwarder.run())
