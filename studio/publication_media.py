"""Explicit public image metadata; never uploads local files to external hosting."""
import hashlib,json
from urllib.parse import urlsplit
from .sources import public_url_shape

UNSET=object()
def validate_media(media,platform,required=False):
 if media in (None,{}):
  if required and platform in ('instagram','youtube','tiktok'):raise ValueError('Для этой площадки укажите публичную HTTPS-ссылку на JPEG или MP4')
  return {}
 if not isinstance(media,dict):raise ValueError('Неверное описание медиа')
 url=media.get('url','')
 if not isinstance(url,str) or len(url)>2000 or not public_url_shape(url) or urlsplit(url).scheme!='https' or urlsplit(url).port not in (None,443) or urlsplit(url).fragment or any(c.isspace() or c=='\\' for c in url):raise ValueError('Нужна публичная HTTPS-ссылка без логина, пароля и локальных адресов')
 if platform in ('youtube','tiktok'):
  allowed={'kind','url','title','privacy','made_for_kids','is_ai_generated'} if platform=='youtube' else {'kind','url'}
  if set(media)-allowed or media.get('kind')!='video':raise ValueError('Для видеоплощадки укажите MP4')
  result={'kind':'video','url':url}
  if platform=='youtube':
   title=media.get('title','');privacy=media.get('privacy','');kids=media.get('made_for_kids');ai=media.get('is_ai_generated')
   if not isinstance(title,str) or len(title)>100 or any(c in title for c in '<>'):raise ValueError('Заголовок YouTube — до 100 символов без угловых скобок')
   if privacy not in ('','private','unlisted','public') or kids is not None and type(kids) is not bool or ai is not None and type(ai) is not bool:raise ValueError('Неверные параметры видеопубликации')
   if required and (not title.strip() or not privacy or type(kids) is not bool or type(ai) is not bool):raise ValueError('Выберите заголовок, видимость, аудиторию и использование ИИ перед одобрением YouTube')
   result.update(title=title,privacy=privacy,made_for_kids=kids,is_ai_generated=ai)
  return result
 if platform!='instagram':raise ValueError('Медиа поддерживается в Instagram, YouTube и TikTok')
 if set(media)-{'kind','url','alt_text','is_ai_generated'} or media.get('kind')!='image':raise ValueError('Неверное описание изображения')
 alt=media.get('alt_text','')
 if not isinstance(alt,str) or len(alt)>1000:raise ValueError('Описание изображения — до 1000 символов')
 result={'kind':'image','url':url,'alt_text':alt}
 if 'is_ai_generated' in media:
  if type(media['is_ai_generated']) is not bool:raise ValueError('Укажите признак использования ИИ в изображении')
  result['is_ai_generated']=media['is_ai_generated']
 return result

def content_digest(text,media=None):
 packet=json.dumps({'content':text,'media':media},sort_keys=True,ensure_ascii=False) if media else text
 return hashlib.sha256(packet.encode('utf-8')).hexdigest()

def validate_post(content,platform,media):
 validate_media(media,platform,required=True)
 if platform=='youtube' and (len(content.encode('utf-8'))>5000 or any(c in content for c in '<>')):raise ValueError('Описание YouTube — до 5000 байт UTF-8 без угловых скобок')
 if platform=='instagram' and len(content)>2200:raise ValueError('Подпись Instagram превышает 2200 символов. Сократите её перед одобрением.')
