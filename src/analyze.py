"""Read-only CSV analysis; Python standard library only. Run from any directory."""
import argparse
import csv
import hashlib
import html
import json
import platform
import re
import sqlite3
import statistics
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def main():
    global ROOT
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, default=ROOT,
                        help='Directory for derived outputs (default: project root)')
    args = parser.parse_args()
    ROOT = args.output_dir.resolve()
    source = args.input.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if any(source.is_relative_to(ROOT / name) for name in ('.cache', 'outputs', 'reports', 'docs')):
        raise ValueError('Input CSV must be outside generated output directories to preserve the source.')
    cache = ROOT / '.cache'
    cache.mkdir(exist_ok=True, parents=True)
    for folder in ['outputs', 'reports/figures', 'docs']:
        (ROOT / folder).mkdir(exist_ok=True, parents=True)
    original_hash = sha256(source)
    con = sqlite3.connect(cache / 'analysis.sqlite')
    con.execute('PRAGMA journal_mode=OFF')
    con.execute('PRAGMA synchronous=OFF')
    con.execute('PRAGMA temp_store=FILE')
    con.execute('DROP TABLE IF EXISTS events')
    con.execute('CREATE TABLE events(user_id INTEGER, item_id INTEGER, behavior INTEGER, category INTEGER, time TEXT, date TEXT, hour INTEGER)')
    rows = invalid = 0
    invalid_reasons = {}
    batch = []
    times = {}
    with source.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        required = ['user_id', 'item_id', 'behavior_type', 'item_category', 'time']
        if reader.fieldnames != required:
            raise ValueError(f'Unexpected schema: {reader.fieldnames}')
        for record in reader:
            rows += 1
            try:
                if None in record or any(not record.get(k) for k in required):
                    raise ValueError('missing_or_extra_field')
                u, i, b, c = [int(record[k]) for k in required[:4]]
                t = record['time']
                # Cache validation per unique hour to avoid parsing 12m identical timestamps.
                if t not in times:
                    dt = datetime.strptime(t, '%Y-%m-%d %H')
                    if dt.strftime('%Y-%m-%d %H') != t:
                        raise ValueError('noncanonical_time')
                    times[t] = (t[:10], dt.hour)
                if min(u, i, c) <= 0 or max(u, i, c) > 2**63 - 1 or b not in (1, 2, 3, 4):
                    raise ValueError('invalid_id_or_behavior')
                date, hour = times[t]
                batch.append((u, i, b, c, t, date, hour))
            except (ValueError, TypeError) as error:
                invalid += 1
                reason = str(error)
                if reason not in ('missing_or_extra_field', 'noncanonical_time', 'invalid_id_or_behavior'):
                    reason = 'invalid_numeric_or_time_format'
                invalid_reasons[reason] = invalid_reasons.get(reason, 0) + 1
            if len(batch) >= 50000:
                con.executemany('INSERT INTO events VALUES(?,?,?,?,?,?,?)', batch)
                batch.clear()
            if rows % 2000000 == 0:
                print(f'Loaded {rows:,} rows', flush=True)
    con.executemany('INSERT INTO events VALUES(?,?,?,?,?,?,?)', batch)
    con.commit()
    print('Computing aggregates', flush=True)
    def query(sql):
        cursor = con.execute(sql)
        return [dict(zip([d[0] for d in cursor.description], row)) for row in cursor]

    def export(name, data):
        if data:
            with (ROOT / 'outputs' / f'{name}.csv').open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(data[0]))
                writer.writeheader()
                writer.writerows(data)
        return data

    overview = query('SELECT COUNT(*) records, COUNT(DISTINCT user_id) users, COUNT(DISTINCT item_id) items, COUNT(DISTINCT category) categories, MIN(time) start, MAX(time) end FROM events')[0]
    if not overview['records']:
        raise ValueError('No valid records after validation; check the input schema and values.')
    behavior = export('behavior', query('SELECT behavior,COUNT(*) events,COUNT(DISTINCT user_id) users FROM events GROUP BY behavior'))
    daily_sql = '''SELECT date,COUNT(*) events,COUNT(DISTINCT user_id) active_users,
        SUM(behavior=1) pv,COUNT(DISTINCT CASE WHEN behavior=1 THEN user_id END) browse_users,
        SUM(behavior=4) purchases,COUNT(DISTINCT CASE WHEN behavior=4 THEN user_id END) buyers,
        SUM(behavior IN (2,3)) intent_events FROM events GROUP BY date ORDER BY date'''
    daily = query(daily_sql)
    if not any(day['date'] == '2014-12-12' for day in daily) or len(daily) < 2:
        raise ValueError('This report requires 2014-12-12 and at least one baseline date.')
    for day in daily:
        day['buyer_rate'] = day['buyers'] / day['active_users']
        day['purchases_per_active'] = day['purchases'] / day['active_users']
        day['purchases_per_buyer'] = day['purchases'] / day['buyers'] if day['buyers'] else 0
        day['purchase_pv_ratio'] = day['purchases'] / day['pv'] if day['pv'] else 0
    export('daily', daily)
    hourly = export('hourly', query('SELECT hour,COUNT(*) events,SUM(behavior=1) pv,COUNT(DISTINCT user_id) active_users,SUM(behavior=4) purchases FROM events GROUP BY hour ORDER BY hour'))
    export('hourly_behavior', query('SELECT hour,behavior,COUNT(*) events FROM events GROUP BY hour,behavior ORDER BY hour,behavior'))
    promo_hour = export('promotion_hourly', query("SELECT hour,SUM(behavior=1) pv,COUNT(DISTINCT user_id) active_users,SUM(behavior=4) purchases FROM events WHERE date='2014-12-12' GROUP BY hour ORDER BY hour"))
    print('Computing user and category metrics', flush=True)
    con.execute('DROP TABLE IF EXISTS buyers')
    con.execute('CREATE TABLE buyers AS SELECT user_id,COUNT(*) purchases,COUNT(DISTINCT date) purchase_days,MAX(date) last_purchase FROM events WHERE behavior=4 GROUP BY user_id')
    users = query('SELECT * FROM buyers')
    # Only aggregate distributions are exported; no individual identifiers.
    export('purchase_frequency', query('SELECT purchases,COUNT(*) users FROM buyers GROUP BY purchases ORDER BY purchases'))
    gaps = query('''WITH days AS (SELECT DISTINCT user_id,date FROM events WHERE behavior=4),
        diffs AS (SELECT julianday(date)-julianday(LAG(date) OVER(PARTITION BY user_id ORDER BY date)) gap FROM days)
        SELECT CAST(gap AS INTEGER) gap_days,COUNT(*) intervals FROM diffs WHERE gap IS NOT NULL GROUP BY gap ORDER BY gap''')
    export('repurchase_intervals', gaps)
    if not users or not gaps or not any(x['behavior'] == 1 for x in behavior):
        raise ValueError('This report requires browsing, purchases and a cross-day repeat purchase.')
    categories = query('SELECT category,SUM(behavior=1) pv,SUM(behavior=4) purchases,COUNT(DISTINCT CASE WHEN behavior=4 THEN user_id END) buyers FROM events GROUP BY category ORDER BY purchases DESC,category ASC')
    export('category_top20', categories[:20])
    print('Checking duplicate records and observable paths', flush=True)
    duplicates = query('SELECT SUM(n-1) extra FROM (SELECT COUNT(*) n FROM events GROUP BY user_id,item_id,behavior,category,time HAVING COUNT(*)>1)')[0]['extra'] or 0
    # Pair-level sequence, strict inequality excludes ambiguous same-hour ordering.
    paths = query('''WITH pairs AS (SELECT user_id,item_id,
        MIN(CASE WHEN behavior=1 THEN time END) first_view,
        MIN(CASE WHEN behavior IN (2,3) THEN time END) first_intent,
        MAX(CASE WHEN behavior=4 THEN time END) last_buy
        FROM events GROUP BY user_id,item_id)
        SELECT COALESCE(SUM(first_view IS NOT NULL),0) viewed_pairs,
        COALESCE(SUM(first_view IS NOT NULL AND last_buy>first_view),0) later_bought_pairs,
        COALESCE(SUM(first_intent>first_view AND last_buy>first_intent),0) ordered_three_stage_pairs
        FROM pairs''')[0]
    export('observable_paths', [paths])
    final_hash = sha256(source)
    checks = {
        'input_unchanged': original_hash == final_hash,
        'row_accounting': overview['records'] + invalid == rows,
        'daily_reconciles': sum(x['events'] for x in daily) == overview['records'],
        'behavior_reconciles': sum(x['events'] for x in behavior) == overview['records'],
        'hourly_reconciles': sum(x['events'] for x in hourly) == overview['records'],
        'purchase_reconciles': sum(x['purchases'] for x in daily) == sum(x['purchases'] for x in users),
        'path_bounds': 0 <= paths['ordered_three_stage_pairs'] <= paths['later_bought_pairs'] <= paths['viewed_pairs'],
        'interval_reconciles': sum(x['intervals'] for x in gaps) == sum(x['purchase_days'] - 1 for x in users),
    }
    manifest = {'input_name': source.name, 'input_bytes': source.stat().st_size, 'sha256_before': original_hash,
        'sha256_after': final_hash, 'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version,
        'rows_read': rows, 'invalid_rows': invalid, 'invalid_reasons': invalid_reasons,
        'identical_extra_rows_retained': duplicates, 'checks': checks}
    (ROOT / 'outputs' / 'validation.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    if not all(checks.values()):
        raise AssertionError(checks)
    summary = {'overview': overview, 'paths': paths, 'repeat_buyers': sum(x['purchase_days'] >= 2 for x in users),
        'buyers': len(users), 'purchase_median': statistics.median(x['purchases'] for x in users),
        'purchase_max': max(x['purchases'] for x in users), 'duplicates': duplicates}
    (ROOT / 'outputs' / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    build_report(overview, behavior, daily, hourly, promo_hour, users, gaps, categories, paths, manifest)
    con.close()
    from sensitivity import run
    run(ROOT)
    from render_site import render_all
    render_all(ROOT)
    print(json.dumps({'overview': overview, 'checks': checks}, ensure_ascii=False), flush=True)


def chart(filename, title, labels, series, kind='line'):
    colors = ['#176b87', '#d85b32']
    width, height = 960, 350
    maximum = max(max(values) for _, values in series) or 1
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}"><rect width="960" height="350" fill="white"/><style>text{{font-family:Arial,Microsoft YaHei,sans-serif;font-size:12px;fill:#263545}}</style>', f'<text x="65" y="25" style="font-size:18px">{html.escape(title)}</text>']
    for step in range(5):
        y = 280 - step * 55
        parts.append(f'<path d="M65 {y}H930" stroke="#e5e9ee"/><text x="5" y="{y+4}">{maximum*step/4:,.0f}</text>')
    for index, (name, values) in enumerate(series):
        if kind == 'bar':
            spacing = 865 / len(values)
            for i, value in enumerate(values):
                bar_height = value / maximum * 220
                parts.append(f'<rect x="{65+i*spacing+spacing*.2:.1f}" y="{280-bar_height:.1f}" width="{spacing*.6:.1f}" height="{bar_height:.1f}" fill="{colors[index]}"/>')
        else:
            points = ' '.join(f'{65+i*865/max(1,len(values)-1):.1f},{280-v/maximum*220:.1f}' for i,v in enumerate(values))
            parts.append(f'<polyline points="{points}" fill="none" stroke="{colors[index]}" stroke-width="2.5"/>')
        parts.append(f'<text x="{65+index*330}" y="340" style="fill:{colors[index]}">{html.escape(name)}</text>')
    for index, label in enumerate(labels):
        if index % max(1,len(labels)//8) == 0 or index == len(labels)-1:
            x = 65+(index+.5)*865/len(labels) if kind == 'bar' else 65+index*865/max(1,len(labels)-1)
            parts.append(f'<text x="{x:.1f}" y="305" text-anchor="middle">{html.escape(str(label))}</text>')
    parts.append('</svg>')
    (ROOT / 'reports' / 'figures' / filename).write_text(''.join(parts), encoding='utf-8')


def build_report(o, behavior, daily, hourly, promo_hour, users, gaps, categories, paths, manifest):
    promo = next(x for x in daily if x['date']=='2014-12-12')
    baseline = [x for x in daily if x['date'] != '2014-12-12']
    mean = lambda key: statistics.mean(x[key] for x in baseline)
    buyers = len(users)
    repeat = sum(x['purchase_days'] >= 2 for x in users)
    intervals = sum(x['intervals'] for x in gaps)
    short = sum(x['intervals'] for x in gaps if x['gap_days'] <= 5)
    weighted_gap = sum(x['gap_days'] * x['intervals'] for x in gaps) / intervals
    peak = max(hourly, key=lambda x:x['pv'])
    counts = {b: 0 for b in (1, 2, 3, 4)}
    counts.update({x['behavior']:x['events'] for x in behavior})
    top_share = sum(x['purchases'] for x in categories[:10]) / counts[4]
    chart('daily_pv.svg', '每日浏览量 PV（仅行为1）', [x['date'][5:] for x in daily], [('PV / 次', [x['pv'] for x in daily])])
    chart('daily_users.svg', '每日活跃用户与购买用户', [x['date'][5:] for x in daily], [('活跃用户 / 人', [x['active_users'] for x in daily]), ('购买用户 / 人', [x['buyers'] for x in daily])])
    chart('hourly.svg', '全观察窗按小时汇总的浏览量', [x['hour'] for x in hourly], [('PV / 次', [x['pv'] for x in hourly])])
    chart('buyer_rate.svg', '每日购买用户渗透率（%）', [x['date'][5:] for x in daily], [('购买用户 / 活跃用户 ×100', [x['buyer_rate']*100 for x in daily])])
    chart('gaps.svg', '相邻购买日间隔分布', [x['gap_days'] for x in gaps], [('间隔数量 / 个', [x['intervals'] for x in gaps])])
    chart('categories.svg', '购买记录数前10类目（按购买数降序）', [x['category'] for x in categories[:10]], [('购买记录 / 条', [x['purchases'] for x in categories[:10]])], kind='bar')
    lines = []
    def add(text): lines.append(text)
    add('# 淘宝用户行为分析报告')
    add('**电商数据分析项目｜流量特征 · 购买行为 · 运营建议**\n\n分析周期：2014-11-18至2014-12-18，共31天。技术工具：Python、SQL（SQLite）、Git。报告日期：2026-12-13。')
    add('## 一、项目背景与核心发现')
    add(f"基于 {o['start']} 至 {o['end']} 的 {o['records']:,} 条有效行为记录，覆盖 {o['users']:,} 位样本用户、{o['items']:,} 个商品和 {o['categories']:,} 个匿名类目。目标是定位流量时段、比较双十二与其他日期的差异，并识别用户购买及商品类目特征。")
    add(f"- 双十二 PV 为 {promo['pv']:,}，相对其余 {len(baseline)} 天日均值高 {promo['pv']/mean('pv')-1:.1%}；购买记录 {promo['purchases']:,} 条，高 {promo['purchases']/mean('purchases')-1:.1%}。\n- 双十二购买用户渗透率 {promo['buyer_rate']:.2%}，其余日期的日均渗透率 {mean('buyer_rate'):.2%}。\n- 全观察窗浏览量最多的小时为 {peak['hour']}:00–{peak['hour']}:59，共 {peak['pv']:,} 次。\n- 有购买记录的用户 {buyers:,} 人，其中至少两个不同自然日购买的用户占 {repeat/buyers:.2%}。\n- 购买记录前十类目合计占 {top_share:.2%}。")
    add('## 二、数据获取、质量与处理')
    add('数据文件为 `user_action (1).csv`，包含用户、商品、行为类型、商品类目与时间五个字段。用户、商品和类目均以匿名标识呈现，适合开展行为统计与关联分析。项目仅输出聚合结果，保留原始数据完整性。数据来源与抽样机制的核验状态见项目说明。')
    add('| 字段 | 含义 | 处理方式 |\n|---|---|---|\n| user_id | 用户标识 | 整数存储，仅作标识 |\n| item_id | 商品标识 | 整数存储，仅作标识 |\n| behavior_type | 1浏览、2收藏、3加购、4购买 | 仅允许1–4 |\n| item_category | 商品类目标识 | 不推断实际类目名称 |\n| time | 小时级行为时间 | 校验格式并派生自然日、小时；时区未知 |')
    add(f"读取 {manifest['rows_read']:,} 行，排除无效行 {manifest['invalid_rows']:,}。完整五字段相同的额外记录为 {manifest['identical_extra_rows_retained']:,} 条。因无事件ID且时间仅到小时，同小时真实重复操作与重复采集无法区分，主分析保留这些记录；事件次数结论对该限制敏感，用户去重指标可作补充。未覆盖的日期之外不填补事件。读取前后 SHA-256 完全一致，详见 `outputs/validation.json`。")
    add('## 三、数据分析过程')
    add('| 步骤 | 实施方法 | 对应产出 |\n|---|---|---|\n| 业务问题拆解 | 将流量、活动日差异、购买路径和跨日购买拆为指标 | 分析主题与指标定义 |\n| 数据检查与处理 | 分批读取CSV，校验空值、取值及时间，派生日期和小时 | SQLite行为明细表 |\n| 流量与活动分析 | 分组聚合日级、小时级指标，对比双十二与其余30天日均 | 每日及小时流量、购买用户占比 |\n| 路径与购买分析 | 同用户商品时间比较；购买日期去重后使用LAG | 可观察路径、跨日购买比例与间隔 |\n| 类目分析 | 按匿名类目汇总浏览、购买记录与购买用户 | 购买记录量前十类目 |\n| 结果验证 | 8项一致性校验，比较重复记录保留与去重口径 | 校验记录与敏感性分析 |\n| 业务建议 | 将观察证据转为待验证动作与评估指标 | 触达、活动、召回与类目诊断方案 |')
    add('关键计算方法：购买用户渗透率=购买用户数/活跃用户数；活动日相对增幅=活动日指标/其余30天算术日均值−1；跨日购买比例=购买日期数≥2的用户数/购买用户数。完整处理步骤、关键SQL与中间结果见 [数据分析过程](../docs/数据分析过程.md)。')
    add('## 四、指标口径')
    add('| 指标 | 定义与边界 |\n|---|---|\n| PV | behavior_type=1 的记录数 |\n| 活跃用户 | 指定周期任意行为的去重用户数 |\n| 浏览用户 | 指定周期浏览行为的去重用户数 |\n| 购买记录数 | behavior_type=4 的记录数；不等于订单数或商品件数 |\n| 购买用户渗透率 | 购买用户数 / 活跃用户数；不是浏览后购买转化率 |\n| 行为次数比 | 购买记录数 / 浏览记录数；不代表同一用户或同商品路径 |\n| 人均购买记录 | 购买记录 / 活跃用户，或购买记录 / 购买用户；不是ARPU或ARPPU |\n| 跨日再次购买用户比例 | 购买天数≥2用户 / 购买用户；不代表同商品复购 |\n| 相邻购买日间隔 | 同用户购买日期去重排序后相邻日期差，单位天 |')
    add('## 五、流量分析')
    add('### 5.1 日级流量')
    add('![每日PV](figures/daily_pv.svg)\n\n![每日用户](figures/daily_users.svg)')
    add(f"双十二活跃用户 {promo['active_users']:,} 人，其余日期日均 {mean('active_users'):,.1f} 人。购买记录的增长与流量变化同时存在，需要进一步看购买用户占比和人均记录。基准使用其余日期的算术日均值，包含活动前后日期，未消除星期、季节及促销前置影响。")
    add('### 5.2 小时流量')
    add('![小时流量](figures/hourly.svg)')
    add('小时曲线汇总整个观察窗内各钟点的行为，反映样本的访问时段特征，可作为触达时段实验的依据。高峰成因仍需结合用户属性与活动触达记录验证。双十二分小时数据见 `outputs/promotion_hourly.csv`；各行为分小时数据见 `outputs/hourly_behavior.csv`。')
    add('## 六、行为结构与购买路径')
    add('| 行为 | 记录数 | 占全部行为 | 去重用户 |\n|---|---:|---:|---:|\n'+'\n'.join(f"| {['浏览','收藏','加购','购买'][x['behavior']-1]} | {x['events']:,} | {x['events']/o['records']:.2%} | {x['users']:,} |" for x in behavior))
    add(f"全窗购买/浏览次数比为 {counts[4]/counts[1]:.2%}。收藏与加购次数之和/浏览次数为 {(counts[2]+counts[3])/counts[1]:.2%}，同一商品可同时收藏及加购，因此该比值不作去重漏斗。")
    add(f"补充同用户同商品的可观察路径：浏览过的用户商品组合 {paths['viewed_pairs']:,} 个；存在更晚小时购买记录的组合 {paths['later_bought_pairs']:,} 个，比例 {paths['later_bought_pairs']/paths['viewed_pairs']:.2%}。其中满足首次浏览 < 首次收藏或加购 < 最后购买的组合 {paths['ordered_three_stage_pairs']:,} 个。")
    add('该路径要求严格跨小时先后；同小时行为无法排序而被排除，可能低估。三阶段采用首次意向的保守规则，如果首次意向早于首次浏览、之后再次有意向也不会计入。未设固定转化窗口，临近观察窗末尾的浏览有更短跟踪期，因此不当作标准转化率或完整漏斗。')
    add('![购买用户渗透率](figures/buyer_rate.svg)')
    add('## 七、用户购买分析')
    add(f"购买用户的人均购买记录 {counts[4]/buyers:.2f} 条，中位数 {statistics.median(x['purchases'] for x in users):.1f} 条，最大值 {max(x['purchases'] for x in users):,} 条，呈现购买频次差异。高频记录用户可作为进一步核查与分层分析对象；用户价值评估还需补充金额、订单及退款信息。")
    add(f"双十二每活跃用户购买记录为 {promo['purchases_per_active']:.3f} 条，其余日期日均 {mean('purchases_per_active'):.3f} 条；每购买用户购买记录为 {promo['purchases_per_buyer']:.3f} 条，其余日期日均 {mean('purchases_per_buyer'):.3f} 条。")
    add(f"至少两个不同自然日购买的用户 {repeat:,} 人，占购买用户 {repeat/buyers:.2%}。观察窗内共 {intervals:,} 个相邻购买日间隔，平均 {weighted_gap:.2f} 天，其中≤5天占 {short/intervals:.2%}。这是间隔加权分布，购买频繁的用户贡献更多间隔。")
    add('![购买日间隔](figures/gaps.svg)')
    add('该分布可用于提出召回时点假设。由于观察窗有限，较长间隔可能未被完整记录，具体召回时机仍需通过固定跟踪窗口的分组实验验证。')
    add('## 八、商品类目分析')
    add('![购买类目](figures/categories.svg)')
    add('| 类目ID | 浏览记录 | 购买记录 | 购买用户 |\n|---|---:|---:|---:|\n'+'\n'.join(f"| {x['category']} | {x['pv']:,} | {x['purchases']:,} | {x['buyers']:,} |" for x in categories[:10]))
    add('按购买记录量排序可确定重点诊断对象。后续结合曝光、价格、库存及利润数据，进一步判断类目经营表现与资源配置优先级。')
    add('## 九、业务建议与验证方案')
    add('| 观察证据 | 待验证动作 | 评估指标与护栏 |\n|---|---|---|\n| 晚间存在浏览高峰 | 随机分组比较高峰前与现有时段触达 | 固定7天同商品购买用户转化；退订率、投诉率 |\n| 双十二购买渗透率变化 | 后续活动设随机留出组，比较增量 | 同窗购买用户比例、增量毛利；退款率与优惠成本 |\n| 跨日购买间隔集中 | 在不同间隔节点随机分配召回或不触达 | 7天新增购买用户、净增购买；触达成本 |\n| 部分类目购买记录较多 | 联合曝光、库存、利润数据诊断 | 曝光到购买用户转化、缺货率、毛利 |')
    add('以上方案为基于样本观察提出的待验证建议，实际业务效果需通过实验评估。分析适用于本次历史样本，不直接推广为当前平台整体表现。')
    add('## 十、结果验证与复现')
    add('重复记录的替代口径对比见 [重复记录敏感性分析](../docs/重复记录敏感性分析.md)。去重操作仅作用于派生查询，不修改原文件。')
    add('使用Python标准库CSV + SQLite全量计算；运行命令见 [项目说明](../README.md)。所有图表由聚合表生成，报告指标均可回溯至分析代码与汇总数据。')
    add(f"自动校验 {sum(manifest['checks'].values())}/{len(manifest['checks'])} 项通过，覆盖原文件指纹、行数核对、不同维度聚合对账、路径边界与购买日间隔。原始CSV读取前后SHA-256一致。进一步的方法说明见 [数据质量与结果验证](../docs/质量评审.md)。")
    markdown = '\n\n'.join(lines)+'\n'
    (ROOT / 'reports' / '调查分析报告.md').write_text(markdown, encoding='utf-8')
    # Small deterministic Markdown renderer for the report's controlled subset.
    def inline(text):
        text = html.escape(text)
        text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
        text = re.sub(r'`([^`]+)`', r'<code>\1</code>', text)
        return re.sub(r'\[([^]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', text)

    parts = []
    for block in lines:
        if block.startswith('#'):
            level = len(block)-len(block.lstrip('#'))
            parts.append(f'<h{level}>{html.escape(block[level:].strip())}</h{level}>')
        elif block.startswith('|'):
            rows = block.splitlines()
            parts.append('<div class="table"><table>')
            for n,row in enumerate(rows):
                if n==1: continue
                tag = 'th' if n==0 else 'td'
                parts.append('<tr>'+''.join(f'<{tag}>{inline(cell.strip())}</{tag}>' for cell in row.strip('|').split('|'))+'</tr>')
            parts.append('</table></div>')
        elif block.startswith('!['):
            for alt,path in re.findall(r'!\[(.*?)\]\((.*?)\)', block):
                parts.append(f'<img alt="{html.escape(alt)}" src="{path}">')
        elif block.startswith('- '):
            parts.append('<ul>'+''.join('<li>'+inline(item[2:])+'</li>' for item in block.splitlines())+'</ul>')
        else:
            parts.append('<p>'+inline(block).replace('\n','<br>')+'</p>')
    document = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>淘宝用户行为分析报告</title><style>body{font:16px/1.85 system-ui,"Microsoft YaHei",sans-serif;color:#243445;background:#eef2f6;margin:0}main{max-width:1050px;margin:32px auto;background:white;padding:48px;border-top:6px solid #176b87}h1,h2{color:#12546c}h1{font-size:32px;letter-spacing:1px}h2{border-bottom:2px solid #dfe9ed;padding-top:24px}a{color:#176b87}img{width:100%;height:auto}code{font-size:14px;background:#f1f5f8;padding:2px 4px}table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:10px;border:1px solid #dbe3e9;text-align:left}th{background:#edf4f7}.table{overflow:auto}@media(max-width:700px){main{padding:20px;margin:0}h1{font-size:26px}}@media print{main{margin:0;padding:0}h2{break-after:avoid}img,table{break-inside:avoid}}</style><main>'+''.join(parts)+'</main></html>'
    (ROOT / 'reports' / 'index.html').write_text(document, encoding='utf-8')


if __name__ == '__main__':
    main()
