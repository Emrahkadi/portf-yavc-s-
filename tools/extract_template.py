#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dashboard/server.py icindeki HTML_TEMPLATE'i dosyaya cikarir"""
import io
import os
import re

SRC = 'dashboard/server.py'
DST = 'dashboard/templates/index.html'

src = io.open(SRC, encoding='utf-8').read()
m = re.search(r'HTML_TEMPLATE = """(.*?)"""', src, re.S)
if not m:
    print('HTML_TEMPLATE bulunamadi')
    raise SystemExit(1)

html = m.group(1)
os.makedirs(os.path.dirname(DST), exist_ok=True)
io.open(DST, 'w', encoding='utf-8').write(html)

print('yazildi: {0} byte -> {1}'.format(len(html), DST))
print(html[:100].replace('\n', ' '))
print('...')
print(html[-100:].replace('\n', ' '))
