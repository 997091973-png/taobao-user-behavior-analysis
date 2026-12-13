"""Verify committed deliverables without access to the original CSV."""
import csv
import json
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]


def read_csv(name):
    with (ROOT/'outputs'/f'{name}.csv').open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = []

    def handle_starttag(self, tag, attrs):
        if tag in ('a', 'img'):
            self.targets.extend(value for key,value in attrs if key in ('href','src'))


def main():
    validation = json.loads((ROOT/'outputs/validation.json').read_text(encoding='utf-8'))
    summary = json.loads((ROOT/'outputs/summary.json').read_text(encoding='utf-8'))
    assert all(validation['checks'].values()), 'Recorded full-data checks failed'
    assert validation['sha256_before'] == validation['sha256_after']
    total = summary['overview']['records']
    daily, hourly, behavior = read_csv('daily'), read_csv('hourly'), read_csv('behavior')
    assert sum(int(x['events']) for x in daily) == total
    assert sum(int(x['events']) for x in hourly) == total
    assert sum(int(x['events']) for x in behavior) == total
    purchases = sum(int(x['purchases']) for x in daily)
    assert sum(int(x['purchases'])*int(x['users']) for x in read_csv('purchase_frequency')) == purchases
    assert sum(int(x['users']) for x in read_csv('purchase_frequency')) == summary['buyers']
    assert sum(int(x['events']) for x in read_csv('deduplicated_daily')) == total-summary['duplicates']
    promo = next(x for x in daily if x['date']=='2014-12-12')
    for day in daily:
        assert abs(float(day['buyer_rate'])-int(day['buyers'])/int(day['active_users'])) < 1e-12
    assert int(promo['purchases']) == 15251 and int(promo['pv']) == 641507
    files = [ROOT/'README.md', *list((ROOT/'docs').glob('*.md')), *list((ROOT/'reports').glob('*.md'))]
    checked = 0
    for file in files:
        content = file.read_text(encoding='utf-8')
        for url in re.findall(r'!?\[[^\]]*\]\(([^)]+)\)', content):
            if '://' in url or url.startswith('#'): continue
            assert (file.parent/unquote(url.split('#')[0])).exists(), (file, url)
            checked += 1
    for file in [ROOT/'index.html', *list((ROOT/'docs').glob('*.html')), ROOT/'reports/index.html']:
        parser = Links()
        parser.feed(file.read_text(encoding='utf-8'))
        for url in parser.targets:
            if '://' in url or url.startswith('#'): continue
            assert not url.endswith('.md'), (file, 'Unrendered Markdown link', url)
            assert (file.parent/unquote(url.split('#')[0])).exists(), (file,url)
            checked += 1
    figures = list((ROOT/'reports/figures').glob('*.svg'))
    assert len(figures) == 6
    for figure in figures: ET.parse(figure)
    print(f'Aggregate evidence reconciles; {checked} local links and 6 SVG files valid.')


if __name__ == '__main__':
    main()
