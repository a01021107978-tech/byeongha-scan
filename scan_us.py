# S&P500 · 다우존스 · 나스닥100 구성 종목만 보는 병하양봉 신호 검색기 (2027-01-01: 미국 전 종목 → 지수 구성 종목)
# 사용: python scan_us.py            → 가장 최근 '끝난' 일봉 기준으로 돌파★ / 되돌림 1~5위 (전체 목록은 scan_out\ 에 CSV)
# 규칙은 지표(병하양봉 v8.12)와 같음:
#   돌파★  = 기준선 7줄(EMA 50·100·150·200·250, VWAP 15, 거가중 100) 모두 위 + 종가 > 직전 60봉 최고가 + 전날 종가 <= 그 전날 기준 60봉 최고가 + 거래량 >= 직전 20일 평균 x2 (x3 = ★★)
#   되돌림 = 돌파★ 뒤 3~20봉 안, 저가 <= 돌파선 + 0.3ATR, 종가 > 돌파선 (돌파★마다 처음 1번)
#   손절   = min(기준선 - 0.2ATR, 종가 - 0.3ATR) · 절반 익절 = 종가 + (종가 - 손절)
# 거래가 너무 적은 종목은 뺌: 종가 >= $5, 20일 평균 거래대금 >= $10M
import os, sys, re, json, time, csv, urllib.request, urllib.parse, datetime as dt, concurrent.futures as cf
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.exists(os.path.join(HERE, 'scan.js')); OUT = os.path.join(HERE, 'scan_out')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36'
def get(url, tries=3):
    for k in range(tries):
        try: return urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=30).read()
        except Exception as e: err = e; time.sleep(1.5 * (k + 1))
    raise err
BAD = ('warrant', 'right', 'unit', 'preferred', 'notes due', 'debenture', 'depositary shares representing',
       # 레버리지·인버스 ETF (개잡주·도박성 제외)
       ' 2x', ' 3x', '-2x', '-3x', '1.5x', '1.25x', '2x ', '3x ', 'ultra', 'leveraged', 'inverse', 'bear ', ' bull ', 'daily target', 'short ')
MINP, MINDV = 10, 20e6   # 주가 $10 이상, 20일 평균 거래대금 $2천만 이상 (동전주·거래 적은 종목 제외)
# 2026-11-28 '움직이는 종목만': 하루 평균 변동폭(ATR) 3.5% 이상 + 6개월(126봉) 상승률 +20% 이상
# bt_tight.py 검증 (미국 2천여 종목, DEV/VAL × 2016 전/후 4칸 모두 기본보다 좋음):
#   돌파★  평균 +1.2/+2.4/+0.6/+0.9% → +3.2/+5.5/+2.3/+3.1%, 20일 안 최고 상승 +7~8% → +13~17%
#   되돌림 평균 +0.6/+1.0/+0.1/+0.7% → +1.4/+2.8/+0.9/+2.3%
#   대형주만(거래대금 $100M↑, S&P500·나스닥100급)은 효과 없음 (VAL 앞 -0.5%) · 저변동(ATR 2%↓)이 '안 움직이는 종목'의 원인
MINATR, MINR126 = 3.5, 0.20
def members():   # 구성 종목은 분기마다 바뀌므로 그때그때 새로 받고, 못 받거나 개수가 이상하면 저장해 둔 명단을 씀
    f = os.path.join(HERE, 'members.json'); M = json.load(open(f, encoding='utf-8')); tk = lambda x: re.sub(r'<[^>]+>', '', x).strip()
    try:
        h = get('https://en.wikipedia.org/wiki/List_of_S%26P_500_companies').decode('utf-8', 'replace'); h = h[h.index('id="constituents"'):]; h = h[:h.index('</table>')]
        L = [tk(re.search(r'<td[^>]*>(.*?)</td>', x, re.S)[1]) for x in h.split('<tr')[1:] if '<td' in x]; L = [x for x in L if re.fullmatch(r'[A-Z.]{1,6}', x)]
        if 490 <= len(L) <= 515: M['sp'] = L
    except Exception as e: print('S&P500 명단은 저장본 사용', e)
    for k, u, lo, hi in (('ndx', 'nasdaq-100-stocks', 98, 106), ('dow', 'dow-jones-stocks', 30, 30)):
        try:
            h = get(f'https://stockanalysis.com/list/{u}/').decode('utf-8', 'replace'); a = h.index('<table'); L = [x.upper() for x in re.findall(r'href="/stocks/([a-z.]+)/"', h[a:h.index('</table>', a)])]
            if lo <= len(set(L)) <= hi: M[k] = L
        except Exception as e: print(k, '명단은 저장본 사용', e)
    return M
def symbols():
    M = members()
    S = {}
    for k, c in (('sp', 'S'), ('ndx', 'N'), ('dow', 'D')):
        for x in M[k]: x = x.replace('.', '-'); S.setdefault(x, [x, False, '']); S[x][2] += c
    return S
NAMES = {}
ALL = []   # 지수 종목 전부의 지금 차트 상태 (종목 찾기 탭이 공정가치와 합쳐서 후보를 고름)
def trace(o, h, l, c, v, k, a, lv):
    """바닥 후보를 차트 흔적이 겹친 가격으로 옮김 (앱 botTrace와 같은 규칙). 기준일 k까지의 자료만 씀"""
    s = max(0, k-1199); o, h, l, c, v = (x[s:k+1] for x in (o, h, l, c, v)); N = len(c); ev = []; vm = [None]*N; sv = 0.0
    for i in range(N):
        sv += v[i]
        if i >= 50: sv -= v[i-50]
        if i >= 49: vm[i] = sv/50
    def prof(b, top):
        lo, hi = min(l[b:]), max(h[b:]); n = int(min(400, max(20, (hi-lo)/(a*.5)))); q = [0.0]*n
        for i in range(b, N): q[min(n-1, max(0, int(((h[i]+l[i]+c[i])/3-lo)/(hi-lo)*n)))] += v[i]
        H = [q[j]*.5 + (q[j-1] if j else 0)*.25 + (q[j+1] if j+1 < n else 0)*.25 for j in range(n)]; m = sum(H)/n
        pk = [j for j in range(1, n-1) if H[j] >= H[j-1] and H[j] > H[j+1] and H[j] > m*1.2]; pk.sort(key=lambda j: -H[j]); return [lo+(j+.5)*(hi-lo)/n for j in pk[:top]]
    ev += [(p, 'vd') for p in prof(max(0, N-250), 4)]
    if N > 400: ev += [(p, 'vw') for p in prof(0, 6)]
    for w, b, q in ((5, N-250, 'pd'), (15, 0, 'pw'), (60, 0, 'pm')): ev += [(l[i], q) for i in range(max(b, w), N-w) if l[i] <= min(l[i-w:i+w+1])]
    tr = [h[0]-l[0]] + [max(h[j]-l[j], abs(h[j]-c[j-1]), abs(l[j]-c[j-1])) for j in range(1, N)]; i = max(1, N-750)
    while i < N-20:
        hi, lo = max(h[i:i+20]), min(l[i:i+20]); e = i+19; b = max(1, e-13); q = sum(tr[b:e+1])/(e+1-b)
        if hi-lo <= 4*q:
            j = i+20
            while j < N and max(hi, h[j])-min(lo, l[j]) <= 4.5*q: hi = max(hi, h[j]); lo = min(lo, l[j]); j += 1
            ev += [(lo, 'bx'), (hi, 'bx')]; i = j
        else: i += 2
    for i in range(max(50, N-500), N):
        r = h[i]-l[i]
        if i >= N-250 and min(o[i], c[i])-l[i] >= .5*r and r >= 1.2*a and v[i] >= 1.5*vm[i]: ev.append((l[i], 'wk'))
        if vm[i] > 0 and v[i] >= 3*vm[i] and c[i] > o[i]: ev += [(l[i], 'bv'), (o[i], 'bv')]
    for n in (200, 500):
        if N >= n+5:
            e = sum(c[:n])/n
            for i in range(n, N): e += (c[i]-e)*2/(n+1)
            ev.append((e, 'ma'))
    R = []; pv = float('inf')   # 후보끼리 겹치지 않게 앞 후보보다 0.75 ATR 이상 아래만
    for p0 in lv:
        bp, bn = p0, -1
        for j in [0] + [x for m in range(1, 9) for x in (-m, m)]:
            p = p0+j*.1*a
            if p > pv-.75*a: continue
            n = len({q for e, q in ev if abs(e-p) <= .35*a})
            if n > bn: bp, bn = p, n
        pv = float(bp if bn >= 2 else p0); R.append(pv)
    return R

def ema_all(c, n):
    o = [None]*len(c)
    if len(c) < n: return o
    e = sum(c[:n])/n; o[n-1] = e
    for i in range(n, len(c)): e += (c[i]-e)*2/(n+1); o[i] = e
    return o

def ema100(c):
    o = [None]*len(c)
    if len(c) < 100: return o
    e = sum(c[:100])/100; o[99] = e
    for i in range(100, len(c)): e += (c[i]-e)*2/101; o[i] = e
    return o

def zone(o, h, l, c, v):
    """바닥 예상 구간 (앱 botZone과 같은 규칙): 100EMA 아래로 간 날 고정, ATR14의 1.3·3.0·5.4배 아래 = 1·2·3차, 8.4배 = 틀린 선"""
    n = len(c); A = []; a = 0.0; M = ema100(c); k = -1; up = 0
    if n < 135: return None
    for i in range(n):
        tr = max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1])) if i else h[i]-l[i]
        a = a + tr/14 if i < 14 else (a*13 + tr)/14; A.append(a)
    for i in range(130, n):
        if k < 0:
            if c[i] < M[i]: k = i; up = 0
            continue
        up = up + 1 if c[i] > M[i] else 0
        if up >= 5: k = -1
        elif c[i] < c[k] - 8.4*A[k]: k = i; up = 0
        elif i - k >= 60: k = i if c[i] < M[i] else -1; up = 0
    if k < 0 or A[k] < c[k]*.002: return None
    lv = [float(c[k] - x*A[k]) for x in (1.3, 3, 5.4)]; lv = trace(o, h, l, c, v, k, A[k], lv) if lv[2] > 0 else lv; lo = min(l[k+1:], default=c[k]) if isinstance(l, list) else (l[k+1:].min() if k+1 < n else c[k])
    return dict(lv=[round(x, 2) for x in lv], inv=round(float(c[k] - 8.4*A[k]), 2), hit=sum(1 for x in lv if lo <= x)) if lv[2] > 0 else None

def ema(c, n):
    if len(c) < n: return None
    e = sum(c[:n]) / n
    for x in c[n:]: e += (x - e) * 2 / (n + 1)
    return e
def wsum(p, v, n):   # VWAP 15 · 거가중 100
    o = [None]*len(p); a = b = 0.0
    for i in range(len(p)):
        a += p[i]*v[i]; b += v[i]
        if i >= n: a -= p[i-n]*v[i-n]; b -= v[i-n]
        if i >= n-1 and b > 0: o[i] = a/b
    return o
def spots(h, l, c, v, A):
    """지금 어떤 자리에 있나 (앱 spot.js·scan.cs와 같은 규칙, 과거 성적은 bt_five.py·bt_retest.py). k=종류 p=기준 가격 f=이 아래 종가면 틀린 자리 a=며칠 전 n=덧붙일 숫자
    hi 신고가(1년) 돌파 · rt 돌파 뒤 리테스트 · ba 바닥 다지고 돌파 · sa 이평선 다시 정배열 + 박스에서 다지는 중 · sb 그 박스 돌파 · e2 200EMA까지 눌렸다 버팀"""
    n = len(c); i = n - 1; R = []
    if n < 260: return R, False
    def es(k):
        e = sum(c[:k]) / k; r = [None]*(k-1) + [e]
        for x in c[k:]: e += (x - e) * 2 / (k + 1); r.append(e)
        return r
    E = [es(k) for k in (50, 100, 150, 200, 250)]; e2 = E[3]; al = [0]*n; rv = [0]*n; pa = [0]*(n+1); pr = [0]*(n+1); ab = [0]*(n+1)
    for k in range(n):
        if k >= 249:
            q = [x[k] for x in E]; al[k] = int(q[0] > q[1] > q[2] > q[3] > q[4]); rv[k] = int(q[0] < q[1] < q[2] < q[3] < q[4])
        pa[k+1] = pa[k] + al[k]; pr[k+1] = pr[k] + rv[k]; ab[k+1] = ab[k] + (1 if k >= 199 and c[k] > e2[k] else 0)
    top = lambda k, w: max(h[k-w:k]); bot = lambda k, w: min(l[k-w:k]); va = lambda k: sum(v[k-20:k]) / 20
    add = lambda k, p, f, a, x: R.append(dict(k=k, p=round(p, 2), f=round(f, 2), a=a, n=x))
    for k in range(i, i-5, -1):   # 신고가 돌파
        if k < 271: break
        L = top(k, 250)
        if c[k] > L and v[k] >= 1.5*va(k) and not any(c[m] > top(m, 250) for m in range(k-20, k)):
            if L - .3*A[i] <= c[i] <= L + 3*A[i]: add('hi', L, L - .5*A[i], i-k, round(v[k]/va(k), 1))
            break
    N = 120; e100 = ema100(c); up = lambda k: c[k] > e100[k] and e100[k] > e100[k-5]   # 리테스트
    last = -99; hit = None
    for k in range(max(N+6, n-160), n):
        L = top(k, N)
        if not (h[k] > L and c[k] >= L - .25*A[k] and up(k)): continue
        if k - last <= 10: last = k; continue
        last = k
        for j in range(k+1, min(i, k+10)+1):
            if c[j] < L - .5*A[j]: break
            if l[j] <= L + .1*A[j] and c[j] <= L + .6*A[j]: hit = (k, j); break
    if hit and i - hit[1] <= 2:
        k, j = hit; L = top(k, N); t = L - .7*A[k]; g = sum(1 for m in range(k-N, k) if h[m] >= t and (m == k-N or h[m-1] < t)); keep = L - .5*A[j]
        if g >= 3 and all(keep <= c[m] <= L + A[m] for m in range(j+1, n)): add('rt', L, keep, i-j, g)
    for k in range(i, i-5, -1):   # 바닥 다지고 60일 최고가 돌파
        if k < 501: break
        L = top(k, 60)
        if c[k] > L and c[k-1] <= top(k-1, 60):
            H1, L1 = top(k, 100), bot(k, 100)
            if top(k, 500) >= 1.5*L1 and H1 <= 1.4*L1 and bot(k, 250) >= .97*L1 and L - .3*A[i] <= c[i] <= L + 3*A[i]: add('ba', L, L - .5*A[i], i-k, round((H1/L1 - 1)*100))
            break
    def born(k):   # 이평선이 오랜 역배열 뒤 처음 정배열이 된 날이 90일 안에 있으면 며칠 전인지
        for m in range(k, max(k-90, 349), -1):
            if al[m] and pa[m] == pa[m-100] and pr[m] - pr[max(0, m-250)] >= 60: return k - m
        return None
    if al[i] and n > 370:
        H4, L4 = top(i, 40), bot(i, 40); b = born(i)
        if b is not None and H4 - L4 <= 7*A[i] and H4 - 1.5*A[i] <= c[i] <= H4: add('sa', H4, L4, 0, b)
        for k in range(i, i-10, -1):
            H4 = top(k, 40)
            if c[k] > H4 and c[k-1] <= top(k-1, 40):
                b = born(k)
                if b is not None and al[k] and top(k-1, 40) - bot(k-1, 40) <= 7*A[k-1]:
                    if H4 - .3*A[i] <= c[i] <= H4 + 3*A[i]: add('sb', H4, H4 - .5*A[i], i-k, b)
                    break
    for k in range(i, i-3, -1):   # 200EMA까지 눌렸다 버팀
        if k >= 260 and ab[k] - ab[k-60] >= 59 and e2[k] > e2[k-20] and l[k] <= e2[k] + .3*A[k] and c[k] > e2[k] and c[i] > e2[i]: add('e2', e2[i], e2[i], i-k, round((c[i]/e2[i] - 1)*100, 1)); break
    return R, bool(al[i])
def market():   # 2026-12-22: SPY가 200EMA 위인가 (아래일 때 돌파★는 과거 거래당 평균 -0.9%)
    try:
        j = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=5y&interval=1d'))['chart']['result'][0]
        c = [x for x in j['indicators']['quote'][0]['close'] if x]; g = c[-1] / ema(c, 200) - 1
        return dict(up=g > 0, gap=round(g, 4))
    except Exception: return None
DATES = []   # 거름망을 통과한 종목들의 마지막(끝난) 봉 날짜 → 가장 최근 날짜 = 기준일
def mid(h, l, L, i): return (max(h[i-L+1:i+1]) + min(l[i-L+1:i+1])) / 2
def analyze(t):
    try:
        j = json.loads(get(f'https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(t)}?range=5y&interval=1d'))
        r = j['chart']['result'][0]; q = r['indicators']['quote'][0]
    except Exception: return None
    B = [(ts, h, l, c, v, o if o else c) for ts, h, l, c, v, o in zip(r.get('timestamp') or [], q['high'], q['low'], q['close'], q['volume'], q['open']) if None not in (h, l, c) and c > 0]
    # 오늘 장중(안 끝난) 봉은 뺌
    meta = r.get('meta', {}); per = (meta.get('currentTradingPeriod') or {}).get('regular') or {}
    now = time.time(); NAMES[t] = (meta.get('longName') or meta.get('shortName') or t)[:60]
    if B and per and per.get('start', 0) <= B[-1][0] and now < per.get('end', 0): B = B[:-1]
    if len(B) < 200: return None
    T = [x[0] for x in B]; h = [x[1] for x in B]; l = [x[2] for x in B]; c = [x[3] for x in B]; v = [x[4] or 0 for x in B]; o = [x[5] for x in B]; n = len(c); i = n - 1
    va = lambda k: sum(v[k-20:k]) / 20
    if c[i] < MINP or va(i) * c[i] < MINDV: return None
    tr = [h[0]-l[0]] + [max(h[k]-l[k], abs(h[k]-c[k-1]), abs(l[k]-c[k-1])) for k in range(1, n)]
    A = [0.0]*n; p = 0
    for k in range(n): p = (p*k + tr[k])/(k+1) if k < 14 else (p*13 + tr[k])/14; A[k] = p
    E5 = [ema_all(c, w) for w in (50, 100, 150, 200, 250)]; e100 = E5[1]; E7 = E5 + [wsum([(h[k]+l[k]+c[k])/3 for k in range(n)], v, 15), wsum(c, v, 100)]
    def star(k):
        if k < 130: return None
        hi = max(h[k-60:k]); hp = max(h[k-61:k-1])
        if c[k] > hi and c[k-1] <= hp and va(k) > 0 and v[k] >= 2*va(k) and all(e[k] is None or c[k] > e[k] for e in E7): return hi, v[k]/va(k)
        return None
    kij = mid(h, l, 26, i); stp = min(kij - 0.2*A[i], c[i] - 0.3*A[i]); R = c[i] - stp
    cloud = min((mid(h, l, 9, i-25) + mid(h, l, 26, i-25)) / 2, mid(h, l, 52, i-25))   # 완익(나머지 정리) 기준선 = 지금 구름 아래쪽
    day = dt.datetime.fromtimestamp(T[i], dt.timezone.utc).strftime('%Y-%m-%d'); DATES.append(day)   # 시세 받은 종목 수·기준일은 거름망 전에 셈
    e50, e200 = ema(c, 50), ema(c, 200); ca, cb = (mid(h, l, 9, i-25) + mid(h, l, 26, i-25)) / 2, mid(h, l, 52, i-25); trig = max(h[i-60:i])
    ago = next((i - k for k in range(i, i-21, -1) if star(k)), None)
    zn = zone(o, h, l, c, v); sp, ald = spots(h, l, c, v, [max(A[k], c[k]*.002) for k in range(n)])
    ALL.append(dict(z=zn, t=t, d=day, c=round(c[i], 2), trig=round(trig, 2), near=round((c[i]/trig-1)*100, 1), vx=round(v[i]/va(i), 1) if va(i) else None, atr=round(A[i]/c[i]*100, 1), r6=round((c[i]/c[i-126]-1)*100), n7=sum(e[i] is not None and c[i] > e[i] for e in E7), m7=sum(e[i] is not None for e in E7), e100=round((c[i]/e100[i]-1)*100, 1),
                    dv=round(va(i)*c[i]/1e6), cl=1 if c[i] > max(ca, cb) else -1 if c[i] < min(ca, cb) else 0, e50=round((c[i]/e50-1)*100, 1), e200=round((c[i]/e200-1)*100, 1) if e200 else None, stop=round(stp, 2), ago=ago, al=ald, sp=sp, ln=[round(c[k], 2) for k in range(i-128, i+1, 2)] if sp else []))
    if A[i] / c[i] * 100 < MINATR or c[i] / c[i-126] - 1 < MINR126: return None   # 안 움직이는 종목·힘 없는 종목 제외 (v2026-11-28)
    base = dict(t=t, date=day, close=round(c[i], 2), stop=round(stp, 2), stop_pct=round(-R/c[i]*100, 1), half=round(c[i]+R, 2), half_pct=round(R/c[i]*100, 1), cloud=round(cloud, 2), cloud_pct=round((cloud/c[i]-1)*100, 1),
                dvol_m=round(va(i)*c[i]/1e6, 1), atr_pct=round(A[i]/c[i]*100, 1), r126=round((c[i]/c[i-126]-1)*100))
    out = []
    s = star(i)
    if s: out.append(dict(base, kind='돌파★★' if s[1] >= 3 else '돌파★', vol_x=round(s[1], 1), line=round(s[0], 2)))
    # 되돌림: 가장 최근 돌파★(3~20봉 전) 뒤 첫 되돌림이 오늘
    for k in range(i-3, i-21, -1):
        s2 = star(k)
        if not s2: continue
        lvl = s2[0]; first = True
        for m in range(k+3, i):
            if l[m] <= lvl + 0.3*A[m] and c[m] > lvl: first = False; break
        if any(star(m) for m in range(k+1, i)): first = False   # 더 새 돌파★가 있으면 그쪽 기준
        if first and l[i] <= lvl + 0.3*A[i] and c[i] > lvl:
            out.append(dict(base, kind='되돌림', vol_x=round(s2[1], 1), line=round(lvl, 2), star_ago=i-k, star_kind='★★' if s2[1] >= 3 else '★'))
        break
    return out
if __name__ == '__main__':
    t0 = time.time()
    if len(sys.argv) > 1:   # python scan_us.py NVDA SOXX … → 그 종목들만 (신호 없으면 안 나옴)
        tick = [a.upper() for a in sys.argv[1:]]; S = {a: (a, False, '') for a in tick}
    else: S = symbols(); tick = sorted(S)
    print('종목 수', len(tick), flush=True)
    res = []; done = 0
    with cf.ThreadPoolExecutor(int(os.environ.get('SCAN_THREADS', '10'))) as ex:
        for o in ex.map(analyze, tick):
            done += 1
            if o: res += o
            if done % 500 == 0: print(f'{done}/{len(tick)} · 신호 {len(res)} · {time.time()-t0:.0f}초', flush=True)
    for x in res: x['name'], x['etf'] = NAMES.get(x['t'], x['t']), ''
    if len(DATES) < (5 if len(sys.argv) > 1 else 300):   # 시세를 거의 못 받음 = 야후 차단·인터넷 문제 → 옛 결과를 덮어쓰지 않고 실패로 끝냄
        if len(sys.argv) == 1 or not DATES: print(f'시세를 받은 종목이 {len(DATES)}개뿐이라 중단'); sys.exit(1)
    from collections import Counter
    day = Counter(DATES).most_common(1)[0][0] if len(sys.argv) == 1 else max(DATES)   # 대부분 종목의 마지막 봉 날짜
    brk = sorted([x for x in res if x['kind'].startswith('돌파') and x['date'] == day], key=lambda x: -x['vol_x'])
    ret = sorted([x for x in res if x['kind'] == '되돌림' and x['date'] == day], key=lambda x: (x['star_kind'] != '★★', -x['stop_pct'] if False else abs(x['stop_pct'])))
    f = '(앱용이라 목록 파일은 안 만듦)'
    if not APP:
        os.makedirs(OUT, exist_ok=True)
        f = os.path.join(OUT, f'scan_{day}.csv' if len(sys.argv) == 1 else 'scan_tickers.csv')   # 종목 몇 개만 볼 땐 하루치 목록을 덮어쓰지 않음
        with open(f, 'w', newline='', encoding='utf-8-sig') as fo:
            cols = ['kind', 't', 'name', 'etf', 'date', 'close', 'vol_x', 'line', 'stop', 'stop_pct', 'half', 'half_pct', 'cloud', 'cloud_pct', 'atr_pct', 'r126', 'dvol_m', 'star_ago', 'star_kind']
            w = csv.DictWriter(fo, fieldnames=cols, extrasaction='ignore'); w.writeheader(); [w.writerow(x) for x in brk + ret]
    print(f'\n기준일 {day} · 돌파 {len(brk)}개 · 되돌림 {len(ret)}개 · {time.time()-t0:.0f}초 · 전체 목록 {f}')
    if len(sys.argv) == 1:   # 전체 검색이면 여의도병하 '종목 찾기' 탭용 파일도 저장 (GitHub에서는 SCAN_OUT_DIR 폴더에)
        ODIR = os.environ.get('SCAN_OUT_DIR') or (HERE if APP else None) or os.path.join(os.path.expanduser('~'), 'OneDrive', 'Desktop', '여의도 클로드', '여의도병하')
        os.makedirs(ODIR, exist_ok=True); YDB = os.path.join(ODIR, 'scan_latest.json')
        try:
            mk = market()
            js = dict(univ='idx', idx={k: v[2] for k, v in S.items()}, names=NAMES, all=[x for x in ALL if x['d'] == day], mkt=mk, date=day, at=dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%d %H:%M'), scanned=len(tick), filters=f'주가 ${MINP} 이상 · 20일 평균 거래대금 ${MINDV/1e6:.0f}M 이상 · 하루 변동폭(ATR) {MINATR}% 이상 · 6개월 +{MINR126*100:.0f}% 이상 · 레버리지/인버스 ETF 제외',
                      brk=brk, ret=ret)
            tmp = YDB + '.tmp'; open(tmp, 'w', encoding='utf-8').write(json.dumps(js, ensure_ascii=False)); os.replace(tmp, YDB); print('여의도병하 저장', YDB)
            # 브리핑용 짧은 글 (GitHub에 올라가서 아침 브리핑이 읽음). 2027-01-02: 돌파 신호보다 '지금 지지 자리에 온 종목'을 앞에 둠
            L = [f'병하 종목찾기 · S&P500·다우존스·나스닥100 종목만 · {day} 종가 기준 · 검색 {js["at"]} KST · {len(tick)}종목 · 기준선 = EMA 50·100·150·200·250, VWAP 15, 거가중 100', '']
            L.append('미국 시장: 확인 못 함' if not mk else f"미국 시장: SPY가 200EMA {'위' if mk['up'] else '아래'} ({mk['gap']*100:+.1f}%)" + ('' if mk['up'] else ' → 평소보다 적게, 나눠서. 돌파는 쉬기')); L.append('')
            KN = dict(e2='200EMA까지 눌렸다 버팀', rt='여러 번 막히던 가격을 넘고 돌아와 버팀'); G = dict(e2=[], rt=[])
            for x in js['all']:   # 하루 1%도 안 움직이는 종목(인수·합병으로 가격이 묶인 경우가 많음)은 뺌
                for q in x['sp']:
                    if q['k'] in G and x['atr'] >= 1: G[q['k']].append((x, q))
            for k in G: G[k].sort(key=lambda y: -y[0]['dv'])
            P, seen = [], set()
            for m in range(max(len(G['e2']), len(G['rt']))):   # 두 가지를 번갈아, 거래 많은 순
                for k in ('e2', 'rt'):
                    if m < len(G[k]) and G[k][m][0]['t'] not in seen: seen.add(G[k][m][0]['t']); P.append(G[k][m])
            L.append(f'① 눌림 = 지금 지지 자리에 온 종목 (거래 많은 순) — 전체 {len(P)}개')
            if not P: L.append('  없음')
            for r, (x, q) in enumerate(P[:8], 1):
                c0, a0 = x['c'], x['c']*x['atr']/100; st = min(q['f'], c0-.5*a0)   # 바로 밑이면 하루 움직임의 절반은 여유를 둠
                L.append(f"  {r}. {x['t']} 눌림 ({NAMES.get(x['t'], x['t'])[:30]}) 종가 ${c0:.2f} · {KN[q['k']]} · {'200EMA' if q['k'] == 'e2' else '넘은 가격'} ${q['p']:.2f} · 기준선 {x['m7']}줄 중 {x['n7']}줄 위 | 손절 ${st:.2f} ({(st/c0-1)*100:+.1f}%, 종가 기준) · 반익 ${c0+2*a0:.2f} ({2*x['atr']:+.1f}%, 하루 움직임의 2배) · 완익 = 절반 판 뒤 산 가격까지 내려오면 나머지")
            L.append('')
            L.append(f'② 돌파 (참고만, 거래량 많은 순) — 전체 {len(brk)}개')
            if not brk: L.append('  없음')
            for r, x in enumerate(brk[:5], 1):
                L.append(f"  {r}. {x['t']} {x['kind']} ({x['name'][:30]}) 종가 ${x['close']} · 거래량 {x['vol_x']}배 · 넘은 가격 ${x['line']} | 손절 ${x['stop']} ({x['stop_pct']}%) · 반익 ${x['half']} (+{x['half_pct']}%) · 완익 = 종가가 구름 아래 (지금 ${x['cloud']}, {x['cloud_pct']}%)")
            L.append('')
            L.append('읽는 법: 손절 = 종가가 이 가격 아래면 틀린 자리(지지가 바로 밑이면 하루 움직임의 절반만큼 여유를 둠) / 반익 = 장중 닿으면 절반 / 눌림은 구름 기준을 쓰지 않음. 비싼지 싼지(공정가치)와 더 아래 지지는 여의도병하에서 종목을 열어 확인. 과거 성적(미국 2,681종목, 같은 날 다른 종목과 비교): 200EMA 눌림은 20일 +0.25%p, 60일 +0.76%p로 조금 나음, 리테스트는 차이 없음. 과거 결과, 권유 아님')
            open(os.path.join(ODIR, 'scan_latest.txt'), 'w', encoding='utf-8').write('\n'.join(L))
            if os.environ.get('SCAN_OUT_DIR'): open(os.path.join(ODIR, f'scan_{day}.txt'), 'w', encoding='utf-8').write('\n'.join(L))
        except Exception as e: print('여의도병하 저장 실패', e)
    for title, L in (('돌파', brk), ('되돌림', ret)):
        print(f'\n== {title} 상위 10')
        for k, x in enumerate(L[:10], 1):
            print(f"{k:2}. {x['kind']:5} {x['t']:6} {x['name'][:34]:34} {x['etf']:3} 종가 {x['close']:>9} 거래량 {x['vol_x']}배 돌파선 {x['line']} 손절 {x['stop']} ({x['stop_pct']}%) 반익 {x['half']} (+{x['half_pct']}%) 완익=구름아래 종가 {x['cloud']} ({x['cloud_pct']}%) ATR {x['atr_pct']}% 거래대금 ${x['dvol_m']}M" + (f" · {x['star_ago']}봉 전 {x['star_kind']}" if title == '되돌림' else ''))
