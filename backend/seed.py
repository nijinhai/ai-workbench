import json
from .db import ROOT, SCHEMA, insert


def load_seed(c):
    data=json.loads((ROOT/"data/seed_all.json").read_text())
    c.execute("BEGIN IMMEDIATE")
    if c.execute("SELECT 1 FROM expected_tasks LIMIT 1").fetchone():
        return {"status":"already_loaded"}
    for table in SCHEMA:
        for index,row in enumerate(data[table]):
            if table=="metric_snapshots":
                row=dict(row,_id=str(index))
            if table=="expected_tasks" and row["task_key"]!="|".join(row[f] for f in ("asset_id","platform","business_date")):
                raise ValueError("业务键不一致")
            insert(c,table,row)
    c.commit()
    return {"status":"loaded","counts":{k:len(v) for k,v in data.items()}}
