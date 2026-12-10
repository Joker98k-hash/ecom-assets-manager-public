"""Run with Python stdlib: python checks/schema_smoke.py
Validates only SQL baseline in disposable in-memory SQLite. NOT application acceptance."""
import sqlite3
from pathlib import Path

root = Path(__file__).resolve().parents[1]
c = sqlite3.connect(":memory:")
c.executescript((root / "schema.sql").read_text(encoding="utf-8"))
c.execute("PRAGMA foreign_keys=ON")
t = "2026-12-09T00:00:00.000Z"
def exec_(sql, *args):
    c.execute(sql, args)

def reject(sql, *args):
    try:
        exec_(sql, *args)
    except sqlite3.IntegrityError:
        return
    raise AssertionError("Expected constraint rejection: " + sql)

exec_("INSERT INTO categories VALUES (?,?,?,?,?,?)", "c1", "置物架", "置物架", 0, t, t)
prod = "INSERT INTO products(id,category_id,sku_code,product_name,created_at,updated_at) VALUES (?,?,?,?,?,?)"
exec_(prod,"p1","c1","001234","示例货架",t,t)
exec_(prod,"p2","c1","001235","另一种货架",t,t)
reject(prod,"p3","c1","001234","重复",t,t)
assert c.execute("SELECT sku_code FROM products WHERE id='p1'").fetchone()[0]=="001234"
scene = "INSERT INTO scenes(id,sku_id,name,name_key,created_at,updated_at) VALUES (?,?,?,?,?,?)"
exec_(scene,"s1","p1","车库架","车库架",t,t)
exec_(scene,"s2","p1","书架","书架",t,t)
reject(scene,"s3","p1","车库架","车库架",t,t)
group = "INSERT INTO image_sets(id,scene_id,created_at,updated_at) VALUES (?,?,?,?)"
for g,s in [("g1","s1"),("g2","s1"),("g3","s2")]:
    exec_(group,g,s,t,t)
asin = "INSERT INTO image_set_asins(id,image_set_id,scene_id,asin,created_at,updated_at) VALUES (?,?,?,?,?,?)"
exec_(asin,"u1","g1","s1","B0DEMO4701",t,t)
exec_(asin,"u2","g1","s1","B0DEMO4702",t,t)
reject(asin,"u3","g2","s1","B0DEMO4701",t,t)
reject(asin,"u4","g3","s1","B0DEMO4703",t,t)
reject(asin,"u5","g2","s1","bad-asin!!",t,t)
assert c.execute("SELECT COUNT(*) FROM image_set_asins WHERE image_set_id='g1'").fetchone()[0]==2
exec_("UPDATE image_set_asins SET image_set_id=? WHERE id=?", "g2", "u1")
assert c.execute("SELECT image_set_id FROM image_set_asins WHERE id='u1'").fetchone()[0]=="g2"
assert c.execute("SELECT image_set_id FROM image_set_asins WHERE id='u2'").fetchone()[0]=="g1"
reject("UPDATE image_set_asins SET image_set_id=? WHERE id=?", "g3", "u1")
asset = ("INSERT INTO assets(id,original_name,content_hash,storage_key,mime_type,"
         "original_width,original_height,display_width,display_height,byte_size,status,created_at,updated_at)"
         " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)")
exec_(asset,"a1","photo.webp","a"*64,"originals/aa/a.webp","image/webp",1464,600,1464,600,1024,"library",t,t)
reject(asset,"a2","dupe.webp","a"*64,"originals/aa/dupe.webp","image/webp",1464,600,1464,600,1024,"library",t,t)
normal = "INSERT INTO image_set_items(id,image_set_id,asset_id,type,sort_order,created_at,updated_at) VALUES (?,?,?,?,?,?,?)"
exec_(normal,"i1","g1","a1","main",0,t,t)
exec_(normal,"i2","g2","a1","main",0,t,t)  # Shared asset, independent placement
reject(normal,"i3","g1","a1","main",0,t,t)
reject("UPDATE assets SET status='trash',deleted_at=? WHERE id='a1'",t)
mod = "INSERT INTO ap_modules(id,image_set_id,title,sort_order,created_at,updated_at) VALUES (?,?,?,?,?,?)"
exec_(mod,"m1","g1","模块 A",0,t,t)
ap = "INSERT INTO image_set_items(id,image_set_id,asset_id,type,module_id,device,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)"
exec_(ap,"i4","g1","a1","ap","m1","pc",t,t)
exec_(ap,"i5","g1","a1","ap","m1","mobile",t,t)
reject(ap,"i6","g1","a1","ap","m1","pc",t,t)
reject(ap,"i7","g2","a1","ap","m1","pc",t,t)
reject("UPDATE ap_modules SET removed_at=? WHERE id='m1'",t)
exec_("UPDATE image_set_items SET removed_at=? WHERE asset_id='a1'",t)
exec_("UPDATE ap_modules SET removed_at=? WHERE id='m1'",t)
exec_("UPDATE assets SET status='trash',deleted_at=? WHERE id='a1'",t)
reject(normal,"i8","g2","a1","main",2,t,t)
reject("UPDATE image_set_items SET removed_at=NULL WHERE id='i1'")
exec_("INSERT INTO data_sources(id,name,provider,file_ref,sheet_ref,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
      "src1","示例来源","wps_sheet","file-demo","sheet-demo",t,t)
j = "INSERT INTO jobs(id,kind,source_id,status,available_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?)"
exec_(j,"j1","sync","src1","queued",t,t,t)
reject(j,"j2","sync","src1","running",t,t,t)
exec_("UPDATE jobs SET status='succeeded' WHERE id='j1'")
exec_(j,"j3","sync","src1","queued",t,t,t)
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
assert not c.execute("PRAGMA foreign_key_check").fetchall()
tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
assert "listings" not in tables and "image_set_versions" not in tables and "skus" not in tables
print("PASS: SKU string, one-record identity, duplicate constraints, ASIN scope, shared asset, A+ pairing, reference protection and per-source sync exclusion.")
