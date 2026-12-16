#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OpenAPI semasini detayli gosterir"""
import json
import sys

spec = json.load(open('openapi_cache.json', encoding='utf-8'))
schemas = spec.get('components', {}).get('schemas', {})


def resolve(ref):
    if not ref:
        return {}
    return schemas.get(ref.split('/')[-1], {})


def show(path, method='post'):
    op = spec['paths'].get(path, {}).get(method)
    if not op:
        print('YOK:', path, method)
        return
    print('=' * 70)
    print(method.upper(), path)
    print('  ', op.get('summary', ''))
    rb = op.get('requestBody', {}).get('content', {}).get('application/json', {})
    sch = rb.get('schema', {})
    s = resolve(sch.get('$ref', '')) if '$ref' in sch else sch
    print('  BODY required:', s.get('required'))
    for k, v in s.get('properties', {}).items():
        t = v.get('type') or v.get('$ref', '').split('/')[-1]
        if 'items' in v:
            t = '[' + (v['items'].get('type') or v['items'].get('$ref', '').split('/')[-1]) + ']'
        print('    -', k, ':', t, v.get('enum') or '', v.get('format') or '')
        if v.get('items', {}).get('$ref'):
            item = resolve(v['items']['$ref'])
            print('        item props:', list(item.get('properties', {}).keys()),
                  'required:', item.get('required'))
            for ik, iv in item.get('properties', {}).items():
                print('          *', ik, ':',
                      iv.get('type') or iv.get('$ref', '').split('/')[-1],
                      iv.get('enum') or '')
    print('  RAW:', json.dumps(s, indent=1)[:2500])


if __name__ == '__main__':
    p = sys.argv[1] if len(sys.argv) > 1 else '/api/dns/v1/zones/{domain}/records'
    m = sys.argv[2] if len(sys.argv) > 2 else 'post'
    show(p, m)
