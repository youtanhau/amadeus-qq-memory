"""Bounded text extraction; opt-in offline Windows OCR for textless PDF pages."""
import base64,io,json,os,re,subprocess,sys,zipfile
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET
MAX_BYTES=5*1024*1024
MAX_TEXT=50000
MAX_OCR_PAGES=10


def worker_environment():
    env={key:os.environ[key] for key in ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP') if key in os.environ}
    env['PYTHONUTF8']='1'
    return env


def native_ocr(payload=None):
    if os.name!='nt':raise ValueError('本地PDF OCR目前需要Windows及已安装的识别语言')
    executable=Path(os.environ.get('SYSTEMROOT',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    command=[str(executable),'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(Path(__file__).with_name('qq_pdf_ocr.ps1'))]
    if payload is None:command.append('-Status')
    try:
        result=subprocess.run(command,input=json.dumps(payload).encode() if payload else None,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=worker_environment(),timeout=55 if payload else 8,creationflags=subprocess.CREATE_NO_WINDOW)
        value=json.loads(result.stdout.decode('utf-8-sig'))
        if result.returncode or 'error' in value:raise ValueError('本地OCR未完成，请检查Windows识别语言或拆分PDF后重试')
        return value
    except (OSError,subprocess.TimeoutExpired,json.JSONDecodeError):raise ValueError('本地OCR不可用或超时，请检查Windows识别语言或拆分PDF后重试') from None


@lru_cache(maxsize=1)
def ocr_status():
    try:return {**native_ocr(),'max_pages':MAX_OCR_PAGES}
    except ValueError:return {'available':False,'languages':[],'max_pages':MAX_OCR_PAGES,'engine':'Windows.Media.Ocr'}

def filename(value):
    if not isinstance(value,str) or not re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]{1,140}\.(?:pdf|docx|txt|md)',value,re.I):raise ValueError('仅支持PDF、DOCX、TXT和Markdown文件名')
    return value

def extract(name,raw,*,ocr=False):
    filename(name)
    if type(ocr) is not bool:raise ValueError('OCR开关无效')
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_BYTES:raise ValueError('文件为空或超过5MB')
    parts=[];total=0;truncated=False;pages=0;ocr_pages=[];ocr_language='';warnings=[]
    def add(label,text):
        nonlocal total,truncated
        text=''.join(c for c in text if ord(c)>=32 or c in '\n\t').strip()
        if not text:return
        available=MAX_TEXT-total-(2 if parts else 0)
        if len(text)>available:text=text[:max(0,available)];truncated=True
        if text:parts.append((label,text));total+=len(text)+(2 if len(parts)>1 else 0)
    suffix=Path(name).suffix.lower()
    if suffix=='.pdf':
        if not raw.startswith(b'%PDF-'):raise ValueError('文件不是有效PDF')
        from pypdf import PdfReader,filters
        for key in ('ZLIB_MAX_OUTPUT_LENGTH','LZW_MAX_OUTPUT_LENGTH','RUN_LENGTH_MAX_OUTPUT_LENGTH','MAX_ARRAY_BASED_STREAM_OUTPUT_LENGTH','MAX_DECLARED_STREAM_LENGTH'):setattr(filters,key,10*1024*1024)
        reader=PdfReader(io.BytesIO(raw),strict=False)
        if reader.is_encrypted:raise ValueError('暂不读取加密PDF，请提供未加密副本')
        pages=len(reader.pages)
        if pages>60:raise ValueError('PDF最多60页，请先拆分')
        pdf_parts=[];textless=[]
        for i,page in enumerate(reader.pages,1):
            if total>=MAX_TEXT:truncated=True;break
            text=page.extract_text() or ''
            pdf_parts.append([i,text,False])
            if not text.strip():textless.append(i)
            # Stop extraction at the existing text limit before rendering any pages.
            total+=len(text)
        total=0
        if textless and ocr:
            selected=textless[:MAX_OCR_PAGES]
            result=native_ocr({'data':base64.b64encode(raw).decode(),'pages':selected})
            recognized={row['page']:row['text'] for row in result['pages']}
            if set(recognized)!=set(selected) or any(not isinstance(v,str) for v in recognized.values()):raise ValueError('本地OCR结果不完整')
            ocr_pages=selected;ocr_language=result['language']
            for part in pdf_parts:
                if part[0] in recognized:
                    part[1]=re.sub(r'(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff，。！？、：；])','',recognized[part[0]])
                    part[2]=True
            warnings.append('OCR为本地识别，可能误认或漏字；请核对原页，不把识别结果当作准确原文。')
            if len(textless)>MAX_OCR_PAGES:truncated=True;warnings.append('超过10页无文字层页面，后续扫描页未识别；请拆分PDF。')
        elif textless:
            truncated=True;warnings.append('部分页面没有可提取文字；本地OCR未开启，这些页面未提供正文。')
        for i,text,recognized in pdf_parts:
            add(f'PDF第{i}页'+('（本地OCR）' if recognized else ''),text)
    elif suffix=='.docx':
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                infos=archive.infolist()
                if len(infos)>1000 or sum(i.file_size for i in infos)>20*1024*1024 or any(i.flag_bits&1 for i in infos):raise ValueError('DOCX压缩结构过大或已加密')
                info=archive.getinfo('word/document.xml')
                if info.file_size>5*1024*1024:raise ValueError('DOCX正文结构过大')
                xml=archive.read(info)
            if b'<!DOCTYPE' in xml.upper() or b'<!ENTITY' in xml.upper():raise ValueError('DOCX含不支持的实体声明')
            root=ET.fromstring(xml);ns='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
            for i,p in enumerate(root.iter(ns+'p'),1):
                if total>=MAX_TEXT:truncated=True;break
                text=''.join((node.text or '') if node.tag==ns+'t' else '\t' if node.tag==ns+'tab' else '\n' if node.tag==ns+'br' else '' for node in p.iter())
                add(f'DOCX第{i}段',text)
        except (KeyError,zipfile.BadZipFile,ET.ParseError):raise ValueError('DOCX正文不可读取') from None
    else:
        try:add('文字正文',raw.decode('utf-8-sig'))
        except UnicodeDecodeError:raise ValueError('TXT/Markdown须为UTF-8') from None
    if not parts:raise ValueError('没有可提取的文字；扫描PDF请开启本地OCR，并确认Windows已安装对应识别语言')
    body='';locations=[]
    for label,text in parts:
        if body:body+='\n\n'
        start=len(body);body+=text;locations.append({'start':start,'end':len(body),'label':label})
    return {'filename':name,'text':body,'locations':locations,'truncated':truncated,'pdf_pages':pages,'characters':len(body),'ocr_pages':ocr_pages,'ocr_language':ocr_language,'warnings':warnings}

def parse_file(name,data,*,ocr=False):
    filename(name)
    if type(ocr) is not bool:raise ValueError('OCR开关无效')
    if not isinstance(data,str) or len(data)>7*1024*1024:raise ValueError('文件内容过大')
    try:raw=base64.b64decode(data,validate=True)
    except Exception:raise ValueError('文件编码无效') from None
    if not 0<len(raw)<=MAX_BYTES:raise ValueError('文件为空或超过5MB')
    env=worker_environment()
    try:
        result=subprocess.run([sys.executable,'-m','server.qq_document_parser'],input=json.dumps({'filename':name,'data':data,'ocr':ocr}).encode(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd=Path(__file__).resolve().parents[1],env=env,timeout=90 if ocr else 25,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        value=json.loads(result.stdout)
    except (subprocess.TimeoutExpired,ValueError):raise ValueError('文档解析超时或失败，请拆分后重试') from None
    if 'error' in value:raise ValueError(value['error'])
    return value

if __name__=='__main__':
    try:
        payload=json.loads(sys.stdin.buffer.read(7*1024*1024+1024));value=extract(payload['filename'],base64.b64decode(payload['data'],validate=True),ocr=payload.get('ocr',False))
    except Exception as error:value={'error':str(error)[:200] or '文档解析失败'}
    sys.stdout.buffer.write(json.dumps(value,ensure_ascii=False).encode())
