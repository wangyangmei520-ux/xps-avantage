"""Add MPD-TMC results to a separate copy of a matching Avantage export."""
import argparse, csv, math, shutil, zipfile
from pathlib import Path
from habd import calculate

def rows(f):
    with f.open(encoding='utf-8-sig',newline='') as stream:
        return list(csv.DictReader(stream))

def run(a):
    fit,src,dst=a.fit.resolve(),a.project.resolve(),a.output.resolve()
    archive=dst.parent/(dst.name+'.zip')
    if dst.exists() or archive.exists() or dst.is_relative_to(src) or dst.is_relative_to(fit):
        raise ValueError('请另选新目录')
    labels=dict(zip(['N1s','N1s Scan A','N1s Scan B','O1s','O1s Scan A'],
                    ['N_CONH','NH3plus','NH2','O_CONH','COOH']))
    table=rows(src/'Peak_parameters.csv')
    ref={(int(r['spectrum'].split('_')[0][1:]),r['label']):r
         for r in rows(fit/'summary.csv') if r['model']=='main'}
    seen=set()
    names={}
    for row in table:
        j=int(row['Sample'])
        key=(j,labels[row['Avantage name']])
        if key in seen or key not in ref or names.setdefault(j,row['Project'])!=row['Project']:
            raise ValueError('工程和拟合样品编号不匹配')
        seen.add(key)
        for source,target in [('Share_pct','share_pct'),('BE_eV','BE_N400_eV'),('Area_CPS_eV','area_CPS_eV')]:
            if not math.isclose(float(row[source]),float(ref[key][target]),abs_tol=1e-7):
                raise ValueError('峰表与拟合结果不一致')
    if not seen or seen!=set(ref): raise ValueError('工程与拟合谱区不完整')
    dest=dst/'HABD'
    calculate(fit,dest,a.atomic)
    for f in src.rglob('*'):
        if f.is_file() and f.suffix.lower() in ('.vgp','.vgd','.csv','.txt') and not f.is_symlink() and f.relative_to(src).parts[0]!='HABD':
            out=dst/f.relative_to(src)
            out.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(f,out)
    with (dst/'HABD汇总.csv').open('x',encoding='utf-8-sig',newline='') as stream:
        w=csv.writer(stream)
        w.writerow(['工程','材料条件','HTML 主值 (mmol/g)','独立分峰 (mmol/g)','元素定量对照 (mmol/g)','说明'])
        for r in rows(dest/'HABD.csv'):
            w.writerow([names[int(r['Sample'])],a.monomer,r['HABD_main_mmol_g'],r['HABD_independent_mmol_g'],r['HABD_elemental_mmol_g'],r['note']])
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for f in dst.rglob('*'):
            if f.is_file():z.write(f,f.relative_to(dst.parent))
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        for f in dst.rglob('*.vgp'):
            assert (src/f.name).read_bytes()==f.read_bytes()
            assert len(list(f.with_suffix('.DATA').glob('*.VGD')))==8
    print(archive)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('fit','project','output'):p.add_argument(arg,type=Path)
    p.add_argument('--monomer',required=True,choices=['MPD-TMC'])
    p.add_argument('--atomic',type=Path)
    run(p.parse_args())
