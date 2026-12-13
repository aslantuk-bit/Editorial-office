#!/usr/bin/env python3
"""Start the local workspace. Only explicitly configured model credentials are loaded."""
import argparse
import os
from pathlib import Path

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=6420)
    parser.add_argument("--data",default=str(Path(__file__).parent/"data"))
    parser.add_argument('--open',action='store_true')
    args=parser.parse_args()
    data=Path(args.data);data.mkdir(parents=True,exist_ok=True)
    # data/local.json (имя связки ключей) читается при импорте: каталог данных задаём до импорта служебных модулей
    os.environ["EDITORIAL_DATA_DIR"]=str(data.resolve())
    from studio.store import Store
    from studio.server import serve
    serve(Store(data/"studio.sqlite"),args.port,args.open)
