#!/usr/bin/env python3
"""Build a local app launcher and pin it without replacing other Dock entries."""
import argparse,json,os,plistlib,secrets,shlex,shutil,subprocess,sys
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote,urlsplit
ROOT=Path(__file__).resolve().parent
from studio.local_identity import local_identity
APP_ID=local_identity()['dock_app_id']
LABEL='Редакция'

def build(destination):
 destination=Path(destination)
 if destination.exists():
  info=destination/'Contents/Info.plist'
  if destination.is_symlink() or not info.is_file() or plistlib.loads(info.read_bytes()).get('CFBundleIdentifier')!=APP_ID:raise ValueError('Неизвестное приложение не заменяется')
 contents=destination/'Contents';binary=contents/'MacOS/EditorialLauncher';resources=contents/'Resources'
 binary.parent.mkdir(parents=True,exist_ok=True);resources.mkdir(parents=True,exist_ok=True)
 config={'CFBundleIdentifier':APP_ID,'CFBundleName':LABEL,'CFBundleDisplayName':LABEL,'CFBundleExecutable':binary.name,'CFBundlePackageType':'APPL','CFBundleVersion':'1','CFBundleShortVersionString':'1.0','CFBundleIconFile':'AppIcon.icns','LSUIElement':False,'NSHighResolutionCapable':True}
 (contents/'Info.plist').write_bytes(plistlib.dumps(config))
 interpreter_dir=str(Path(sys.executable).absolute().parent)
 binary.write_text('#!/bin/zsh\nexport PATH='+shlex.quote(interpreter_dir+':/usr/bin:/bin:/usr/sbin:/sbin')+'\nexec /bin/zsh '+shlex.quote(str(ROOT/'Открыть редакцию.command'))+'\n')
 binary.chmod(0o755)
 shutil.copyfile(ROOT/'desktop/AppIcon.icns',resources/'AppIcon.icns')
 return destination

def preferences():
 result=subprocess.run(['/usr/bin/defaults','export','com.apple.dock','-'],capture_output=True,check=True)
 return plistlib.loads(result.stdout),result.stdout

def refers(tile,path):
 value=tile.get('tile-data',{}).get('file-data',{}).get('_CFURLString','')
 try:return Path(unquote(urlsplit(value).path)).resolve()==path.resolve()
 except (ValueError,OSError):return False

def status(app):
 config,_=preferences()
 info=app/'Contents/Info.plist'
 valid=info.is_file() and not app.is_symlink() and plistlib.loads(info.read_bytes()).get('CFBundleIdentifier')==APP_ID
 return {'application':str(app),'installed':valid,'pinned':any(refers(t,app) for t in config.get('persistent-apps',[]))}

def install():
 app=Path.home()/'Applications'/f'{LABEL}.app'
 if app.parent.is_symlink():raise ValueError('Каталог Applications является ссылкой; установка не выполнялась')
 build(app)
 subprocess.run(['/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister','-f',str(app)],check=True,capture_output=True)
 before,raw=preferences();tiles=before.get('persistent-apps',[])
 if not any(refers(t,app) for t in tiles):
  backup=ROOT/'artifacts'/('dock-before-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.plist');backup.parent.mkdir(parents=True,exist_ok=True)
  fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'wb') as file:file.write(raw)
  guid=secrets.randbits(32)
  while guid in {t.get('GUID') for t in tiles}:guid=secrets.randbits(32)
  entry={'GUID':guid,'tile-type':'file-tile','tile-data':{'bundle-identifier':APP_ID,'file-data':{'_CFURLString':app.as_uri()+'/','_CFURLStringType':15},'file-label':LABEL,'file-type':41}}
  xml=plistlib.dumps(entry).decode();item=xml[xml.index('<dict>'):xml.rindex('</dict>')+7]
  subprocess.run(['/usr/bin/defaults','write','com.apple.dock','persistent-apps','-array-add',item],check=True,capture_output=True)
  after,_=preferences()
  remaining=[t.get('GUID') for t in after.get('persistent-apps',[]) if not refers(t,app)]
  if remaining!=[t.get('GUID') for t in tiles] or not any(refers(t,app) for t in after.get('persistent-apps',[])):raise ValueError('Изменение Dock требует проверки; прежние настройки сохранены в artifacts')
 subprocess.run(['/usr/bin/killall','Dock'],check=False,capture_output=True)
 return status(app)

def main():
 parser=argparse.ArgumentParser(description='Значок Редакции в Dock macOS')
 parser.add_argument('command',choices=['build','install','status']);parser.add_argument('--output',type=Path,default=ROOT/'artifacts/dock-build/Редакция.app')
 args=parser.parse_args()
 if args.command=='build':print(json.dumps({'built':str(build(args.output))},ensure_ascii=False))
 elif args.command=='install':print(json.dumps(install(),ensure_ascii=False))
 else:print(json.dumps(status(Path.home()/'Applications/Редакция.app'),ensure_ascii=False))
if __name__=='__main__':main()
