"""Single-account OCI signup assistant. Local desktop, not Docker.
Install: pip install playwright python-dotenv; python -m playwright install chromium
Run: python registration.py --init; edit ~/.config/oci-auto-vps/.env.registration; python registration.py
Browser profile is private; do not share or commit it. No payment secrets.
"""
import argparse
import csv
import os
import pathlib
import re
import stat
import unittest
from urllib.parse import urlsplit

PRIVATE = pathlib.Path.home() / '.config' / 'oci-auto-vps'
SIGNUP = 'https://signup.oraclecloud.com/'
HOSTS = {'signup.oraclecloud.com', 'signup.cloud.oracle.com'}
TEMPLATE = '''# Single eligible account, owner-authorized. Never include PAN/CVV/OTP/password.
OCI_REG_FIRST_NAME=
OCI_REG_LAST_NAME=
OCI_REG_EMAIL=
OCI_REG_PHONE=
OCI_REG_ADDRESS1=
OCI_REG_ADDRESS2=
OCI_REG_WARD=
OCI_REG_CITY=
OCI_REG_STATE=
OCI_REG_POSTAL_CODE=
OCI_REG_POSTAL_CSV=
OCI_REG_COUNTRY=Vietnam
OCI_REG_ACCOUNT_NAME=
OCI_REG_HOME_REGION=Singapore
OCI_REG_OWNER_CONFIRMED=false
'''
FIELDS = {
    'FIRST_NAME': ('First Name', 'Given Name'),
    'LAST_NAME': ('Last Name', 'Family Name', 'Surname'),
    'EMAIL': ('Email', 'Email Address'),
    'PHONE': ('Phone Number', 'Mobile Phone', 'Phone'),
    'ADDRESS1': ('Address Line 1', 'Street Address', 'Address 1'),
    'ADDRESS2': ('Address Line 2', 'Address 2'),
    'CITY': ('City',),
    'STATE': ('State / Province', 'State/Province', 'State', 'Province'),
    'POSTAL_CODE': ('Postal Code', 'ZIP Code', 'ZIP / Postal Code'),
    'ACCOUNT_NAME': ('Cloud Account Name',),
}

def trusted(url):
    p = urlsplit(url)
    return p.scheme == 'https' and p.hostname in HOSTS and p.port in (None, 443) and not p.username and not p.password


def normalize_phone(value):
    p = re.sub(r'[\s().-]', '', value)
    if p.startswith('0'):
        p = '+84' + p[1:]
    if not re.fullmatch(r'\+84[1-9][0-9]{8,9}', p):
        raise ValueError('Check Vietnamese phone format')
    return p


def postal_lookup(path, ward, city):
    # CSV must be obtained/verified from an official postal source by the operator.
    # Columns: ward,city,postal_code,source. Never guess or use an ambiguous match.
    if not ward or not city:
        raise ValueError('Ward and city are required for postal lookup')
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    codes = {r['postal_code'].strip() for r in rows
             if r['ward'].strip().casefold() == ward.strip().casefold()
             and r['city'].strip().casefold() == city.strip().casefold()
             and r.get('source', '').strip()}
    if len(codes) != 1:
        raise ValueError('Postal code not uniquely verified; confirm manually')
    return next(iter(codes))


def prepare(env):
    c = {k: (env.get('OCI_REG_' + k) or '').strip() for k in (*FIELDS, 'WARD', 'COUNTRY', 'HOME_REGION', 'POSTAL_CSV', 'OWNER_CONFIRMED')}
    if c['OWNER_CONFIRMED'].lower() != 'true':
        raise ValueError('Owner authorization and eligibility confirmation required')
    if c['COUNTRY'] != 'Vietnam':
        raise ValueError('This configuration supports genuine Vietnam billing addresses only')
    required = ('FIRST_NAME', 'LAST_NAME', 'EMAIL', 'PHONE', 'ADDRESS1', 'CITY', 'STATE', 'HOME_REGION')
    missing = [k for k in required if not c[k]]
    if missing:
        raise ValueError('Missing fields: ' + ', '.join(missing))
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', c['EMAIL']):
        raise ValueError('Invalid email format')
    c['PHONE'] = normalize_phone(c['PHONE'])
    if not c['POSTAL_CODE'] and c['POSTAL_CSV']:
        c['POSTAL_CODE'] = postal_lookup(c['POSTAL_CSV'], c['WARD'], c['CITY'])
    if not re.fullmatch(r'[0-9]{5}', c['POSTAL_CODE']):
        raise ValueError('Supply verified 5-digit Vietnam postal code')
    return c


def fill_page(page, c):
    if not trusted(page.url):
        return [], ['Outside allowlisted Oracle signup origin; no actions taken']
    filled, review = [], []
    for key, labels in FIELDS.items():
        if not c.get(key):
            continue
        for label in labels:
            if not trusted(page.url):
                return filled, review + ['Origin changed; stopped']
            loc = page.get_by_label(label, exact=True)
            if loc.count() != 1 or not loc.is_visible() or not loc.is_editable():
                continue
            # Only recognized text/email/tel inputs; no passwords, codes, cards, iframes.
            if loc.evaluate('(e) => e.tagName === "INPUT" && ["text","email","tel"].includes(e.type)') is not True:
                continue
            auto = (loc.get_attribute('autocomplete') or '').lower().split()
            if any(x.startswith('cc-') or x in ('one-time-code', 'current-password', 'new-password') for x in auto):
                continue
            if loc.input_value(timeout=2000):
                review.append(key + ': existing value retained')
            else:
                if not trusted(page.url):
                    return filled, review + ['Origin changed; stopped']
                loc.fill(c[key], timeout=2000)
                filled.append(key)
            break
    for key, label in [('COUNTRY', 'Country'), ('HOME_REGION', 'Home Region')]:
        if not trusted(page.url):
            return filled, review + ['Origin changed; stopped']
        loc = page.get_by_label(label, exact=True)
        if loc.count() != 1 or not loc.is_visible() or not loc.is_enabled():
            continue
        if loc.evaluate('(e) => e.tagName === \"SELECT\"') is not True:
            continue
        opts = loc.locator('option').all_text_contents()
        if opts.count(c[key]) != 1:
            review.append(key + ': choose manually from available regions/countries')
            continue
        current = loc.locator('option:checked').text_content() or ''
        if current == c[key]:
            continue
        if loc.input_value() and current.strip() and not re.match(r'^(select|choose)', current.strip(), re.I):
            review.append(key + ': existing selection retained; review manually')
            continue
        if not trusted(page.url):
            return filled, review + ['Origin changed; stopped']
        loc.select_option(label=c[key], timeout=2000)
        filled.append(key)
    return filled, review


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--env', default=str(PRIVATE / '.env.registration'))
    p.add_argument('--init', action='store_true')
    p.add_argument('--check', action='store_true')
    p.add_argument('--self-test', action='store_true')
    args = p.parse_args()
    if args.self_test:
        unittest.main(argv=['registration'], exit=True)
    path = pathlib.Path(args.env)
    if args.init:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
            f.write(TEMPLATE)
        print('Private template created; edit locally.')
        return
    if os.name == 'posix' and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise SystemExit('Restrict configuration: chmod 600 ' + str(path))
    from dotenv import dotenv_values
    c = prepare(dotenv_values(path, interpolate=False))
    if args.check:
        print('Configuration validated; no signup attempted.')
        return
    from playwright.sync_api import sync_playwright
    # An isolated, private profile retains only local browser state. No tracing/recording.
    profile = PRIVATE / 'browser-profile'
    PRIVATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    profile.mkdir(mode=0o700, exist_ok=True)
    if os.name == 'posix': profile.chmod(0o700)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile), headless=False)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            if page.url == 'about:blank': page.goto(SIGNUP, wait_until='domcontentloaded')
            print('Review country and home region in the official form: ' + c['HOME_REGION'])
            print('Enter = fill visible empty ordinary fields; q = close. Complete all submissions and verification yourself.')
            while True:
                if input('After navigating to the next step, press Enter (or q): ').strip().lower() == 'q': break
                pages = [x for x in ctx.pages if trusted(x.url)]
                if len(pages) != 1:
                    print('Open exactly one official signup tab before filling.'); continue
                try:
                    filled, review = fill_page(pages[0], c)
                    print('Filled field names:', ', '.join(filled) or 'none')
                    print('Review:', '; '.join(review) or 'Check form visually; finish verification manually')
                except Exception:
                    print('Form changed or unavailable; review in browser. No retry or submission performed.')
        finally:
            ctx.close()


class LocalTests(unittest.TestCase):
    def test_origin(self):
        self.assertTrue(trusted(SIGNUP))
        for url in ('http://signup.oraclecloud.com', 'https://signup.oraclecloud.com.evil.test', 'https://evil.test@signup.oraclecloud.com', 'https://signup.oraclecloud.com:8443'):
            self.assertFalse(trusted(url))
    def test_phone(self):
        self.assertEqual(normalize_phone('090 123 4567'), '+84901234567')
        with self.assertRaises(ValueError): normalize_phone('123')
    def test_owner_gate(self):
        with self.assertRaises(ValueError): prepare({})
    def test_postal(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f=pathlib.Path(d)/'codes.csv'; f.write_text('ward,city,postal_code,source\nWard A,City A,12345,fixture\n')
            self.assertEqual(postal_lookup(f,'Ward A','City A'),'12345')
            with self.assertRaises(ValueError): postal_lookup(f,'Unknown','City A')

if __name__ == '__main__': main()
