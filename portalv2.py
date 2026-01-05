import discord
from telegram.ext import ApplicationBuilder
import logging
import re
import sqlite3
import requests
from datetime import datetime
import os
from typing import Dict, List, Any, TypedDict
from dotenv import load_dotenv
import signal
import sys
import asyncio
from dataclasses import dataclass
from contextlib import contextmanager

# Ensure data directory exists
DATA_DIR = 'data'
os.makedirs(DATA_DIR, exist_ok=True)

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(DATA_DIR, 'bot.log'))
    ]
)
logger = logging.getLogger(__name__)

class TelegramTarget(TypedDict):
    chat_id: int
    thread_id: int

class DatabaseManager:
    """Manages database operations for the bot."""
    def __init__(self, db_path: str = None):
        if db_path is None:
            db_path = os.path.join(DATA_DIR, 'bot_activity.db')
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        """Initialize database and create necessary tables."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
            CREATE TABLE IF NOT EXISTS message_log (
                discord_message_id INTEGER,
                telegram_message_id INTEGER,
                telegram_chat_id INTEGER,
                telegram_thread_id INTEGER,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            ''')
            conn.commit()

    @contextmanager
    def get_connection(self):
        """Context manager for database connections."""
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def log_message(self, discord_id: int, telegram_id: int, chat_id: int, thread_id: int):
        """Log a message forwarding event."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
            INSERT INTO message_log 
            (discord_message_id, telegram_message_id, telegram_chat_id, telegram_thread_id)
            VALUES (?, ?, ?, ?)
            ''', (discord_id, telegram_id, chat_id, thread_id))
            conn.commit()

class Config:
    """Configuration management for the bot."""
    def __init__(self):
        # Load environment variables
        load_dotenv()
        
        # Get tokens and webhook URL from environment variables
        self.discord_token = os.getenv('DISCORD_TOKEN')
        self.telegram_token = os.getenv('PORTALV2_TOKEN')
        self.webhook_url = os.getenv('DISCORD_WEBHOOK_URL')
        
        # Validate configuration
        self._validate_config()
        
        # Channel mapping configuration
        self.discord_channel_to_telegram: Dict[int, List[TelegramTarget]] = {
            1277143062312911034: [
                {'chat_id': -1002476496009, 'thread_id': 25},
                {'chat_id': -1002488291406, 'thread_id': 37},
                {'chat_id': -1002268557158, 'thread_id': 61},
            ],  # 🗞│head-line

            1277145745711169608: [{'chat_id': -1002476496009, 'thread_id': 23}],  # 🔹│market-information FX
            1277143361286832128: [{'chat_id': -1002476496009, 'thread_id': 25}],  # 💍│newspaper
            1294634162317164555: [{'chat_id': -1002476496009, 'thread_id': 27}],  # 🖍│market-outlook
            1277144215595520000: [{'chat_id': -1002476496009, 'thread_id': 29}],  # 💵│forex-signal
            1281074310580146206: [{'chat_id': -1002476496009, 'thread_id': 31}],  # 🥤│commodity-signal

            1277146488790585375: [{'chat_id': -1002488291406, 'thread_id': 4}],   # 🔹│stocks-update  STOCKS
            1304787836897333269: [{'chat_id': -1002488291406, 'thread_id': 7}],   # 📈│stock-information
            1304788403014991942: [{'chat_id': -1002488291406, 'thread_id': 9}],   # 🖍│newspaper
            1298930892709953546: [{'chat_id': -1002488291406, 'thread_id': 11}],  # 🇺🇸│us-stocks
            1298931688088408104: [{'chat_id': -1002488291406, 'thread_id': 13}],  # 🌱│stock-investment
            1277274186858893446: [{'chat_id': -1002488291406, 'thread_id': 15}],  # 💵│swing-trading-signal
            1277146533334220831: [{'chat_id': -1002488291406, 'thread_id': 17}],  # 💵│day-trading-signal
            1277962019491807235: [{'chat_id': -1002488291406, 'thread_id': 19}],  # 📖│stock-knowledge

            1277147084449124444: [{'chat_id': -1002268557158, 'thread_id': 4}],   # 🔹│news-and-information  CRYPTO
            1294849394763497586: [{'chat_id': -1002268557158, 'thread_id': 6}],   # 🖍│bitcoin-eth
            1277255849701806152: [{'chat_id': -1002268557158, 'thread_id': 8}],   # 🛍│trading-signal
            1302985279812010015: [{'chat_id': -1002268557158, 'thread_id': 10}],  # 🖌│market-outlook
            1304351398728699914: [{'chat_id': -1002268557158, 'thread_id': 12}],  # 🌾│research-and-investment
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
        self.db = DatabaseManager()
        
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
    def clean_message(text: str) -> str:
        """Clean Discord message text by removing mentions and special characters."""
        text = re.sub(r'<@!?&?\d+>', '', text)  # Remove Discord mentions
        text = re.sub(r'@(everyone|here)', '', text)  # Remove @everyone and @here
        text = re.sub(r'`+', '', text)  # Remove backticks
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

    async def handle_discord_message(self, message: discord.Message):
        """Handle incoming Discord messages."""
        if message.author == self.discord_client.user:
            return

        logger.info(f"[Discord] Pesan diterima dari channel ID={message.channel.id}, content={message.content}")

        if message.channel.id in self.config.discord_channel_to_telegram:
            await self.forward_message_to_all_targets(message)

    async def forward_message_to_all_targets(self, message: discord.Message):
        """Forward a Discord message to all configured Telegram targets."""
        telegram_targets = self.config.discord_channel_to_telegram[message.channel.id]
        clean_content = self.clean_message(message.content) if message.content else ""

        for target in telegram_targets:
            try:
                # Forward text content if present
                if clean_content:
                    sent_message = await self.telegram_app.bot.send_message(
                        chat_id=target['chat_id'],
                        text=clean_content,
                        parse_mode=None,
                        message_thread_id=target['thread_id']
                    )
                    self.db.log_message(
                        message.id, 
                        sent_message.message_id,
                        target['chat_id'],
                        target['thread_id']
                    )
                    logger.info(f"[Telegram] Pesan berhasil diteruskan ke {target['chat_id']}/{target['thread_id']}")

                # Forward attachments if present
                if message.attachments:
                    for attachment in message.attachments:
                        sent_message = await self.telegram_app.bot.send_photo(
                            chat_id=target['chat_id'],
                            photo=attachment.url,
                            message_thread_id=target['thread_id']
                        )
                        self.db.log_message(
                            message.id,
                            sent_message.message_id,
                            target['chat_id'],
                            target['thread_id']
                        )
                        logger.info(f"[Telegram] Lampiran berhasil diteruskan ke {target['chat_id']}/{target['thread_id']}")

            except Exception as e:
                error_msg = f"Gagal meneruskan pesan ke {target['chat_id']}/{target['thread_id']}: {str(e)}"
                logger.error(f"[Telegram] {error_msg}")
                await self.send_to_webhook(WebhookMessage(
                    error_msg,
                    title="Error",
                    color=15158332
                ))
                continue

        await self.send_to_webhook(WebhookMessage(
            f"Pesan dari channel {message.channel.id} berhasil diteruskan ke {len(telegram_targets)} target",
            title="Pesan Terkirim"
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
