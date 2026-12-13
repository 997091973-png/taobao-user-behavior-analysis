"""Compare retained-event and exact-five-field-distinct daily aggregates."""
import csv
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(root=None):
    root = Path(root) if root is not None else ROOT
    con = sqlite3.connect(root / '.cache' / 'analysis.sqlite')
    sql = '''WITH unique_events AS (
        SELECT user_id,item_id,behavior,category,time,date FROM events
        GROUP BY user_id,item_id,behavior,category,time
    ) SELECT date,COUNT(*) events,SUM(behavior=1) pv,SUM(behavior=4) purchases
      FROM unique_events GROUP BY date ORDER BY date'''
    cur = con.execute(sql)
    rows = [dict(zip([x[0] for x in cur.description], row)) for row in cur]
    con.close()
    with (root / 'outputs' / 'deduplicated_daily.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with (root / 'outputs' / 'daily.csv').open(encoding='utf-8-sig') as f:
        raw = list(csv.DictReader(f))
    scenarios = [('保留全部行为', raw), ('五字段完全相同记录仅保留一条', rows)]
    lines = ['# 重复记录敏感性分析',
        '此处去重仅为替代统计口径，不修改原始数据，也不主张完全相同记录均为错误。',
        '| 口径 | 总记录 | 总PV | 总购买记录 | 双十二PV相对其余日均增幅 | 双十二购买记录相对其余日均增幅 |',
        '|---|---:|---:|---:|---:|---:|']
    for name,data in scenarios:
        promo = next(x for x in data if x['date']=='2014-12-12')
        baseline = [x for x in data if x['date']!='2014-12-12']
        pv_change = int(promo['pv'])/(sum(int(x['pv']) for x in baseline)/len(baseline))-1
        buy_change = int(promo['purchases'])/(sum(int(x['purchases']) for x in baseline)/len(baseline))-1
        lines.append(f"| {name} | {sum(int(x['events']) for x in data):,} | {sum(int(x['pv']) for x in data):,} | {sum(int(x['purchases']) for x in data):,} | {pv_change:.2%} | {buy_change:.2%} |")
    lines += ['', '按周期去重用户、用户商品路径及去重购买日的计算不受完全相同五字段记录影响；行为次数、行为次数比及人均记录会变化。',
        '两种口径仅检验对重复记录处理规则的敏感性，不构成置信区间，也不能用于确认真实事件数量。完整逐日替代口径见 `outputs/deduplicated_daily.csv`。']
    (root / 'docs' / '重复记录敏感性分析.md').write_text('\n\n'.join(lines[:2])+'\n\n'+'\n'.join(lines[2:]), encoding='utf-8')
    print('\n'.join(lines), flush=True)


if __name__ == '__main__':
    run()
