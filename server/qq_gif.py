"""Small local GIF effects for user-supplied QQ attachments."""
import io
from PIL import Image, ImageDraw, ImageOps
from server.chat_stickers import MAX_BYTES

EFFECTS = {'pet': '摸头动图', 'reverse': '倒放动图', 'fast': '两倍速动图', 'glitch': '故障风动图'}
MAX_PIXELS = 48_000_000


def animate(data, effect):
    if effect not in EFFECTS:
        raise ValueError('这个动图效果暂不可用。')
    with Image.open(io.BytesIO(data)) as source:
        if source.format not in {'PNG', 'JPEG', 'WEBP', 'GIF'} or source.width * source.height > MAX_PIXELS:
            raise ValueError('请发一张较小的图片或 GIF。')
        if effect in ('reverse', 'fast'):
            frames, durations = [], []
            limit = min(100, MAX_PIXELS // (source.width * source.height))
            for index in range(limit + 1):
                try:
                    source.seek(index)
                except EOFError:
                    break
                if index == limit:
                    raise ValueError('这张动图太长，发一段短一点的吧。')
                frame = source.convert('RGBA')
                frame.thumbnail((320, 320))
                frames.append(frame)
                durations.append(max(20, int(source.info.get('duration') or 100)))
            if len(frames) < 2:
                raise ValueError('倒放和加速需要一张有多帧的动图。')
            if effect == 'reverse':
                frames.reverse()
                durations.reverse()
            else:
                durations = [max(20, value // 2) for value in durations]
        else:
            picture = ImageOps.exif_transpose(source).convert('RGBA')
            picture.thumbnail((220, 220))
            frames = [effect_frame(picture, effect, phase) for phase in (0, 1, 2, 3, 2, 1)]
            durations = [90] * len(frames)
    out = io.BytesIO()
    frames[0].save(out, 'GIF', save_all=True, append_images=frames[1:], duration=durations, loop=0, disposal=2)
    if out.tell() > MAX_BYTES:
        raise ValueError('加工后的动图超过 3 MB，换一张短一点的试试。')
    return out.getvalue()


def effect_frame(picture, effect, phase):
    canvas = Image.new('RGBA', (256, 256), '#ece5fa')
    w, h = picture.size
    if effect == 'pet':
        squish = 6 * phase
        image = picture.resize((w + squish, max(1, h - squish)), Image.Resampling.LANCZOS)
        canvas.alpha_composite(image, ((256-image.width)//2, 239-image.height))
        top = max(18, 239-image.height)
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((111, top-19, 197, top+19), radius=16, fill='#ffe4d5', outline='#78596e', width=3)
        draw.rounded_rectangle((171, top-19, 221, top+19), radius=9, fill='#d9c9ff', outline='#78596e', width=3)
    else:
        canvas.alpha_composite(picture, ((256-w)//2, (256-h)//2))
        original = canvas.copy()
        for y in (48+9*phase, 114-7*phase, 178+5*phase):
            strip = original.crop((0, y, 256, y+8))
            canvas.paste(strip, (phase*7-9, y))
        draw = ImageDraw.Draw(canvas)
        draw.line((15, 32+35*phase, 241, 32+35*phase), fill='#ca59db', width=2)
    return canvas
