# 下載臺中市都市計畫圖 GIS（市府開放資料，SHP / TWD67），轉成 WGS84 並切成 0.01 度小格，
# 給網站用座標查「使用分區、建蔽率」。輸出：data/zoning/attrs.json、meta.json、t/<ix>_<iy>.json
import io, json, os, re, sys, zipfile, glob, shutil, urllib.request, http.cookiejar
import shapefile
from pyproj import Transformer
from shapely.geometry import shape, box, mapping
from shapely.validation import make_valid

# 臺中市107年都市計畫圖(GIS)_TWD97（大台中，含建蔽率、容積率）
META_CSV = 'https://newdatacenter.taichung.gov.tw/api/v1/no-auth/resource.download?rid=c49043ec-74fd-4b29-8fc9-4cb16ff2182c'
FALLBACK_ID = '1KKUOT6Uzw_H36eC3wLxXAb8eJBpuClgh'
CRS_HINT = 'TWD97'
OUT = 'data/zoning'
CELL = 0.01
UA = {'User-Agent': 'Mozilla/5.0 prop-compare zoning builder'}

cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

def get(url):
    r = op.open(urllib.request.Request(url, headers=UA), timeout=300)
    return r.read(), r.headers.get('Content-Type', '')

def drive_id():
    try:
        b, _ = get(META_CSV)
        t = b.decode('utf-8', 'ignore')
        global CRS_HINT
        if 'TWD67' in t: CRS_HINT = 'TWD67'
        m = re.search(r'drive\.google\.com/file/d/([\w-]+)', t)
        if m: return m.group(1)
    except Exception as e:
        print('meta csv 讀取失敗', e)
    return FALLBACK_ID

def download(fid):
    for u in (f'https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t',
              f'https://drive.google.com/uc?export=download&id={fid}'):
        b, ct = get(u)
        if b[:2] == b'PK' or b[:6] == b"7z\xbc\xaf'\x1c": return b
        m = re.search(rb'name="uuid" value="([^"]+)"', b)
        if m:
            b, ct = get(u + '&uuid=' + m.group(1).decode())
            if b[:2] == b'PK' or b[:6] == b"7z\xbc\xaf'\x1c": return b
        print('非 zip 回應', u, ct, b[:200])
    sys.exit('下載失敗')

def main():
    fid = drive_id(); print('drive id', fid)
    raw = download(fid)
    tmp = '/tmp/zoning'; shutil.rmtree(tmp, ignore_errors=True)
    if raw[:2] != b'PK':  # 市府新版是 7z
        import py7zr
        with py7zr.SevenZipFile(io.BytesIO(raw)) as sz: sz.extractall(tmp)
        raw = None
    def unzip(zf, dest):
        for info in zf.infolist():
            raw = info.filename
            if not (info.flag_bits & 0x800):
                try: raw = raw.encode('cp437').decode('cp950')
                except Exception: pass
            path = os.path.join(dest, raw)
            if info.is_dir(): os.makedirs(path, exist_ok=True); continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            data = zf.read(info)
            if raw.lower().endswith('.zip'):
                unzip(zipfile.ZipFile(io.BytesIO(data)), path[:-4])
            else:
                open(path, 'wb').write(data)
    if raw: unzip(zipfile.ZipFile(io.BytesIO(raw)), tmp)
    listing = [(os.path.relpath(f, tmp), os.path.getsize(f)) for f in glob.glob(tmp + '/**/*', recursive=True) if os.path.isfile(f)]
    print('files', listing[:200])
    shps = sorted([f for f in glob.glob(tmp + '/**/*', recursive=True) if f.lower().endswith('.shp')], key=os.path.getsize, reverse=True)
    print('shp 檔', [(os.path.relpath(s, tmp), os.path.getsize(s)) for s in shps])
    prj = ''
    for s in shps:
        p = s[:-4] + '.prj'
        if not os.path.exists(p): p = s[:-4] + '.PRJ'
        if os.path.exists(p): prj = open(p, encoding='latin1').read(); break
    print('prj', prj[:300])
    # TWD67 TM2（若 prj 寫 TWD97 / 1997 就用 TWD97）
    if re.search(r'1997|TWD97|TWD_1997', prj) or (not prj and CRS_HINT == 'TWD97'):
        src = '+proj=tmerc +lat_0=0 +lon_0=121 +k=0.9999 +x_0=250000 +y_0=0 +ellps=GRS80 +units=m +no_defs'
    else:
        src = ('+proj=tmerc +lat_0=0 +lon_0=121 +k=0.9999 +x_0=250000 +y_0=0 +ellps=aust_SA '
               '+towgs84=-752,-358,-179,-0.0000011698,0.0000018398,0.0000009822,0.00002329 +units=m +no_defs')
    tf = Transformer.from_crs(src, 'EPSG:4326', always_xy=True)

    attrs, aidx, tiles, fields_all, samples = [], {}, {}, {}, []
    for s in shps:
        enc = 'cp950'
        cpg = next((s[:-4] + e for e in ('.cpg', '.CPG') if os.path.exists(s[:-4] + e)), '')
        if cpg:
            c = open(cpg).read().strip().lower()
            if 'utf' in c: enc = 'utf-8'
        try:
            r = shapefile.Reader(s, encoding=enc)
            r.record(0)
        except Exception:
            r = shapefile.Reader(s, encoding='utf-8', encodingErrors='replace')
        names = [f[0] for f in r.fields[1:]]
        fields_all[os.path.basename(s)] = {'type': r.shapeType, 'n': len(r), 'fields': names,
            'sample': [{k: str(v) for k, v in r.record(i).as_dict().items()} for i in range(min(3, len(r)))]}
        if r.shapeType not in (5, 15, 25):
            print('略過非面圖層', s, r.shapeType); continue
        DROP = re.compile(r'(^|_)ID$|編號|面積|AREA|LEN|SHAPE|OBJECTID|FID|日期|文號|備註|街廓|圖名|坐標|座標|計畫案名', re.I)
        n = 0
        for sr in r.iterShapeRecords():
            rec = sr.record.as_dict()
            if len(samples) < 12: samples.append({k: str(v) for k, v in rec.items()})
            try:
                g = shape(sr.shape.__geo_interface__)
            except Exception:
                continue
            if g.is_empty: continue
            from shapely.ops import transform as stf
            g = stf(lambda x, y, z=None: tf.transform(x, y), g)
            if not g.is_valid: g = make_valid(g)
            g = g.simplify(0.00001, preserve_topology=True)
            key = json.dumps({k: (str(v).strip() if v is not None else '') for k, v in rec.items() if not DROP.search(k)}, ensure_ascii=False, sort_keys=True)
            if key not in aidx:
                aidx[key] = len(attrs); attrs.append(json.loads(key))
            ai = aidx[key]
            x0, y0, x1, y1 = g.bounds
            for ix in range(int(x0 // CELL), int(x1 // CELL) + 1):
                for iy in range(int(y0 // CELL), int(y1 // CELL) + 1):
                    cb = box(ix * CELL, iy * CELL, (ix + 1) * CELL, (iy + 1) * CELL)
                    c = g.intersection(cb)
                    if c.is_empty: continue
                    polys = [c] if c.geom_type == 'Polygon' else [p for p in getattr(c, 'geoms', []) if p.geom_type == 'Polygon']
                    for p in polys:
                        if p.area < 1e-10: continue
                        rings = [[[round(x, 6), round(y, 6)] for x, y in p.exterior.coords]]
                        rings += [[[round(x, 6), round(y, 6)] for x, y in h.coords] for h in p.interiors]
                        tiles.setdefault(f'{ix}_{iy}', []).append([ai, rings])
            n += 1
        print(os.path.basename(s), '筆數', n)

    shutil.rmtree(OUT, ignore_errors=True); os.makedirs(OUT + '/t')
    for k, v in tiles.items():
        with open(f'{OUT}/t/{k}.json', 'w', encoding='utf-8') as f:
            json.dump(v, f, ensure_ascii=False, separators=(',', ':'))
    with open(OUT + '/attrs.json', 'w', encoding='utf-8') as f:
        json.dump(attrs, f, ensure_ascii=False, separators=(',', ':'))
    with open(OUT + '/meta.json', 'w', encoding='utf-8') as f:
        json.dump({'cell': CELL, 'drive': fid, 'files': listing[:300], 'fields': fields_all, 'samples': samples,
                   'tiles': len(tiles), 'attrs': len(attrs), 'prj': prj[:300], 'crs': CRS_HINT}, f, ensure_ascii=False, indent=1)
    print('tiles', len(tiles), 'attrs', len(attrs))

if __name__ == '__main__':
    main()
