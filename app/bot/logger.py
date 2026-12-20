"""
Loglama sistemi - renkli ve detaylı loglar
"""
import logging
import os
from datetime import datetime
from colorama import init, Fore, Style

init(autoreset=True)


class ColoredFormatter(logging.Formatter):
    """Renkli log formatı"""

    COLORS = {
        'DEBUG': Fore.CYAN,
        'INFO': Fore.GREEN,
        'WARNING': Fore.YELLOW,
        'ERROR': Fore.RED,
        'CRITICAL': Fore.MAGENTA + Style.BRIGHT,
    }

    def format(self, record):
        color = self.COLORS.get(record.levelname, '')
        record.msg = f"{color}{record.msg}{Style.RESET_ALL}"
        return super().format(record)


def setup_logger(name="btc_bot"):
    """Logger kurulumu"""
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)

    # Konsol çıktısı
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(ColoredFormatter(
        '%(asctime)s | %(levelname)s | %(message)s',
        datefmt='%H:%M:%S'
    ))
    logger.addHandler(console_handler)

    # Dosya çıktısı
    # BOT_LOG_DIR: testler gercek log dosyasini kirletmesin diye
    # gecici dizine yonlendirebilir (tests/conftest.py).
    log_dir = os.getenv("BOT_LOG_DIR", "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(
        log_dir, f"bot_{datetime.now().strftime('%Y%m%d')}.log")
    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    file_handler.setFormatter(logging.Formatter(
        '%(asctime)s | %(levelname)s | %(message)s'
    ))
    logger.addHandler(file_handler)

    return logger


# Global logger
log = setup_logger()
