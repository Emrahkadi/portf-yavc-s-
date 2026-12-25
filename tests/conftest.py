# -*- coding: utf-8 -*-
"""
Testler gercek calisma dosyalarina YAZMAMALI.

Eskiden testler data/bot_state.json (panelin okudugu dosya), app/data/bot.db
ve logs/bot_YYYYMMDD.log dosyalarina yaziyordu: panel test islemlerini
gercek islem gibi gosteriyor, loglar sahte "kapanis emri BASARISIZ"
satirlariyla doluyordu. Bu dosya, test modulleri import edilmeden once
tum bu yollari gecici bir dizine yonlendirir.
"""
import os
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_APP = os.path.join(_ROOT, 'app')
if _APP not in sys.path:
    sys.path.insert(0, _APP)

_TMP = tempfile.mkdtemp(prefix='btcbot-tests-')
os.environ['BOT_STATE_FILE'] = os.path.join(_TMP, 'bot_state.json')
os.environ['BOT_DB_FILE'] = os.path.join(_TMP, 'bot.db')
os.environ['BOT_LOG_DIR'] = os.path.join(_TMP, 'logs')
# Eski testler grid ve 1 saatlik trend modunu dener; DCA modu acikken bunlar islem
# acmaz. DCA'nin ana programa baglantisi: test_dca_glue.py (modu kendisi acar).
os.environ['DCA_ENABLED'] = 'false'
os.environ['COUNCIL_FEED_ENABLED'] = 'false'          # testler internete cikmaz
