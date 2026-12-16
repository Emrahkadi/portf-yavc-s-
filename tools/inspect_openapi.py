"""Hostinger OpenAPI spec inceleme araci."""
import json
import sys

import requests

SPEC_URL = 'https://developers.hostinger.com/openapi/openapi.json'

spec = requests.get(SPEC_URL, timeout=60).json()
schemas = spec.get('components', {}).get('schemas', {})


def resolve(ref):
    if not ref:
        return {}
    name = ref.split('/')[-1]
    return schemas.get(name, {})


def show(path, methods=None):
    if path not in spec['paths']:
        print('YOK:', path)
        return
    print('=' * 72)
    print(path)
    for m, op in spec['paths'][path].items():
        if m not in ('get', 'post', 'put', 'delete', 'patch'):
            continue
        if methods and m not in methods:
            continue
        print(' ', m.upper(), '-', op.get('summary', ''))
        desc = op.get('description', '')[:300].replace('\n', ' ')
        if desc:
            print('     ', desc)
        rb = op.get('requestBody', {}).get('content', {}).get('application/json', {}).get('schema', {})
        if rb:
            sch = resolve(rb.get('$ref', '')) if '$ref' in rb else rb
            props = sch.get('properties', {})
            req = sch.get('required', [])
            if props:
                print('     BODY:')
                for k, v in props.items():
                    t = v.get('type') or v.get('$ref', '').split('/')[-1]
                    enum = v.get('enum')
                    enums = ' enum=' + str(enum) if enum else ''
                    print('       -', k, ':', t, enums, '(ZORUNLU)' if k in req else '')
        params = op.get('parameters', [])
        pathp = [p for p in params if p.get('in') == 'path']
        if pathp:
            print('     PATH:', ', '.join(
                '{' + p['name'] + '}' for p in pathp))


if __name__ == '__main__':
    targets = sys.argv[1:] or [
        '/api/hosting/v1/websites',
        '/api/hosting/v1/accounts/{username}/websites/{domain}/subdomains',
        '/api/hosting/v1/accounts/{username}/websites/{domain}/ssl/setup',
        '/api/hosting/v1/accounts/{username}/websites/{domain}/ssl/status',
    ]
    for t in targets:
        show(t)
