ACT_QUOTE='Официальный документ о передаче прав на программный код.'


class CloudFixture:
 config={'allow_external':True}
 def __init__(self):self.calls=[];self.searches=[];self.schemas=[]
 def search(self,brief,title,url,**kw):
  self.searches.append((brief,title,url,kw))
  return {'summary':'Найден первоисточник.','sources':[{'url':'https://official.example.org/act','title':'Текст документа'}],'queries':['право на код'],'searched_at':'2026-11-24T00:00:00+00:00'}
 def complete(self,messages,schema=None):
  self.calls.append(messages);self.schemas.append(schema);prompt=messages[-1]['content']
  if 'поисковых вопросов' in prompt:return {'questions':['Текст договора о передаче кода','Практика передачи исходного кода']}
  if 'support_urls' in prompt:return {'support_urls':['https://official.example.org/act']}
  if 'verdicts' in prompt:return {'verdicts':[{'id':'c','verdict':'supported'}],'notes':'Учебная проверка завершена.','remarks':[],'sources':[{'id':'act','authority':'primary','document_type':'act','identity_quote':ACT_QUOTE,'reason':'Из текста документа'},{'id':'article','authority':'secondary','document_type':'news','identity_quote':'','reason':'Обзор'}]}
  return {'title':'Передача кода заказчику','body':'Я считаю, что заказчику нужен исходный код.\n\nДоговор предусматривает передачу исходного кода.','kk_body':'Тапсырыс берушіге бастапқы код керек деп санаймын.\n\nШарт бастапқы кодты беруді көздейді.','en_body':'I believe the client needs the source code.\n\nThe contract provides for handing over the source code.','angle':'Что получает заказчик','claims':[{'id':'c','text':'Предусмотрена передача исходного кода','kind':'fact','central':False,'evidence':[{'source_id':'act','quote':'предусматривает передачу исходного кода','role':'support'}]},{'id':'o','text':'Заказчику нужен исходный код','kind':'opinion','central':True,'evidence':[]}],'notes':''}
