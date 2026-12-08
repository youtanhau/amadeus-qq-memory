"""Anonymous HTTPS text retrieval with a checked, pinned destination per hop."""
import asyncio
import base64
import http.client
import ipaddress
import re
import socket
import ssl
import time
import zlib
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.request import getproxies, proxy_bypass


def public_url(value):
    if not isinstance(value,str) or not 1<=len(value)<=1500 or re.search(r'[\s\x00-\x1f\x7f\\]',value):raise ValueError('公开链接无效')
    try:
        parsed=urlsplit(value);host=(parsed.hostname or '').rstrip('.').encode('idna').decode('ascii').lower()
        if parsed.scheme!='https' or parsed.username is not None or parsed.password is not None or parsed.port not in (None,443) or '%' in host:raise ValueError()
        try:
            address=ipaddress.ip_address(host)
            if not address.is_global:raise ValueError('非公网地址')
            host='['+address.compressed+']' if address.version==6 else address.compressed
        except ValueError:
            if (':' in host or '.' not in host or not re.fullmatch(r'[a-z0-9.-]+',host)
                    or re.fullmatch(r'[0-9.]+',host) or host.endswith(('.localhost','.local','.internal','.lan','.home'))):raise ValueError()
        return urlunsplit(('https',host,quote(parsed.path or '/',safe="/:@!$&'()*+,;=-._~%"),quote(parsed.query,safe="/:?@!$&'()*+,;=-._~%"),''))
    except (ValueError,UnicodeError):raise ValueError('仅支持无凭据、默认端口的公网 HTTPS 链接') from None


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self,host,address,*,timeout,proxy=None):
        super().__init__(host,443,timeout=timeout,context=ssl.create_default_context())
        self.address=address;self.proxy=proxy

    def connect(self):
        if self.proxy:
            proxy=urlsplit(self.proxy)
            if proxy.scheme!='http' or not proxy.hostname:raise ValueError('网页代理需支持 HTTP CONNECT')
            headers={'Host':('['+self.address+']' if ':' in self.address else self.address)+':443'}
            if proxy.username is not None:
                credentials=unquote(proxy.username)+':'+unquote(proxy.password or '')
                headers['Proxy-Authorization']='Basic '+base64.b64encode(credentials.encode()).decode('ascii')
            self.set_tunnel(self.address,443,headers=headers)
            self.sock=socket.create_connection((proxy.hostname,proxy.port or 80),self.timeout)
            self._tunnel()
        else:self.sock=socket.create_connection((self.address,443),self.timeout)
        # CONNECT targets the checked IP; certificate validation/SNI still use
        # the original hostname, never a second DNS lookup or disabled TLS check.
        self.sock=self._context.wrap_socket(self.sock,server_hostname=self.host)


HTML_TYPES = ('text/html','application/xhtml+xml')
IMAGE_TYPES = ('image/jpeg','image/png','image/webp','image/gif')


def fetch_one(url,address,deadline,content_types=HTML_TYPES,*,binary=False):
    parsed=urlsplit(url);remaining=deadline-time.monotonic()
    if remaining<=0:raise TimeoutError()
    proxies=getproxies()
    proxy=None if proxy_bypass(parsed.hostname) else proxies.get('https') or proxies.get('all') or proxies.get('http')
    connection=PinnedHTTPSConnection(parsed.hostname,address,timeout=min(15,remaining),proxy=proxy)
    try:
        connection.request('GET',urlunsplit(('','',parsed.path or '/',parsed.query,'')),headers={
            'Host':parsed.netloc,'User-Agent':'Mozilla/5.0 AmadeusPublicReader/1.0','Accept':','.join(content_types),'Accept-Encoding':'gzip, deflate'})
        response=connection.getresponse()
        if response.status in (301,302,303,307,308):
            location=response.getheader('Location')
            if not location:raise ValueError('重定向缺少地址')
            return None,location
        if response.status!=200:raise ValueError('网页不可读')
        if response.headers.get_content_type() not in content_types:raise ValueError('链接的内容类型不受支持')
        encoding=response.getheader('Content-Encoding','identity').lower()
        if encoding not in ('','identity','gzip','deflate'):raise ValueError('网页压缩格式暂不支持')
        decoder=zlib.decompressobj(16+zlib.MAX_WBITS if encoding=='gzip' else zlib.MAX_WBITS) if encoding in ('gzip','deflate') else None
        body=bytearray();received=0
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError()
            if connection.sock:connection.sock.settimeout(min(15,remaining))
            chunk=response.read(16384)
            if not chunk:break
            received+=len(chunk)
            if received>2_000_000:raise ValueError('网页超过2 MB限制')
            try:body.extend(decoder.decompress(chunk,2_000_001-len(body)) if decoder else chunk)
            except zlib.error:raise ValueError('网页压缩正文不可读') from None
            if len(body)>2_000_000:raise ValueError('网页超过2 MB限制')
        if decoder and (not decoder.eof or decoder.unused_data):raise ValueError('网页压缩正文不完整或包含多段内容')
        if binary:return bytes(body),None
        try:return bytes(body).decode(response.headers.get_content_charset() or 'utf-8',errors='replace'),None
        except LookupError:raise ValueError('网页编码不可读') from None
    finally:connection.close()


async def fetch_public_resource(url, *, content_types, timeout, binary=False):
    deadline=time.monotonic()+timeout
    async with asyncio.timeout(timeout):
        for _ in range(4):
            url=public_url(url)
            addresses=await asyncio.get_running_loop().getaddrinfo(urlsplit(url).hostname,443,type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):raise ValueError('网页解析到了非公网地址')
            args = () if content_types == HTML_TYPES else (content_types,)
            options={'binary':True} if binary else {}
            content,redirect=await asyncio.to_thread(fetch_one,url,addresses[0][4][0],deadline,*args,**options)
            if redirect is None:return content,url
            url=public_url(urljoin(url,redirect))
    raise ValueError('网页重定向次数过多')


async def fetch_general_page(url, *, content_types=HTML_TYPES):
    return await fetch_public_resource(url,content_types=content_types,timeout=35)


async def fetch_public_image(url):
    data,_=await fetch_public_resource(url,content_types=IMAGE_TYPES,timeout=8,binary=True)
    return data
