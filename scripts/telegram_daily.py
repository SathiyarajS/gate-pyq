#!/usr/bin/env python3
"""Post the GATE CSE question of the day to a Telegram channel.

  python scripts/telegram_daily.py              # post today's question (needs the two secrets below)
  python scripts/telegram_daily.py --dry-run    # print what would be posted and save the image

Environment: TELEGRAM_BOT_TOKEN (from @BotFather) and TELEGRAM_CHAT_ID (the channel, e.g. @gatecsdaily;
the bot must be an admin of it). Without them the script prints what it would post and exits cleanly.

The question comes from a fixed, subject-rotated shuffle of questions that have an official key, are in
the current syllabus, carry no discrepancy note and have their original image. Questions do not repeat
until the pool cycles, if the pool stays unchanged. Single-answer MCQs get a quiz poll; the post links
to the question's page for the solution.
"""
import argparse, datetime, io, json, os, random, re, sys, urllib.error, urllib.request, uuid
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Same list and order as build_site.TITLES (tests/test_telegram_daily.py checks it).
TITLES = ['Digital Logic','Computer Organization & Architecture','Programming in C','Data Structures','Algorithms','Theory of Computation','Compiler Design','Operating Systems','Database Management Systems','Computer Networks','General Aptitude','Discrete Mathematics','Engineering Mathematics & Other Topics']
START = datetime.date(2026, 12, 7)  # day 0 of the order
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
FIRST_YEAR = 2010


def load(name, default=None):
    path = ROOT / name
    return json.loads(path.read_text()) if path.exists() else default


def pool():
    """Questions eligible for the daily post, in their fixed order."""
    papers = {p['paper_id']: p for p in load('data/papers.json')}
    topics = load('data/topics.json', {}); syllabus = load('data/syllabus.json', {})
    off = {(s, t) for s, entries in syllabus.get('not_listed', {}).items() for t in entries}
    images = load('site-assets/q/manifest.json', {})
    out = []
    for q in load('data/questions.json'):
        subject = q['subject']; year = papers[q['paper_id']]['year']
        topic = topics.get(subject, {}).get('assign', {}).get(q['question_id'])
        kind = q['question_type'].upper()
        if (subject == 'excluded' or year < FIRST_YEAR or kind not in ('MCQ', 'MSQ', 'NAT') or q.get('official_answer') is None
                or q['discrepancy_ids'] or not topic or topic in ('unreviewed', 'other') or (subject, topic) in off
                or not 1 <= len(images.get(q['question_id'], [])) <= 2):
            continue
        titles = {t['id']: t['title'] for t in topics[subject]['topics']}
        out.append(dict(q, year=year, kind=kind, subject_title=TITLES[int(subject[:2]) - 1], topic_title=titles.get(topic, ''),
                        images=[e['file'] for e in sorted(images[q['question_id']], key=lambda e: e['index'])]))
    out.sort(key=lambda q: q['question_id'])
    random.Random('gate-pyq-daily').shuffle(out)
    return out


def rotate_subjects(questions):
    """Interleave the shuffle while keeping each subject's share of the pool."""
    queues = {}
    for question in questions:
        queues.setdefault(question['subject'], deque()).append(question)
    weights = {subject: len(queue) for subject, queue in queues.items()}
    credit = dict.fromkeys(queues, 0)
    total = len(questions)
    ordered = []
    previous = None
    while queues:
        for subject in queues:
            credit[subject] += weights[subject]
        if not ordered:
            # Preserve the original first day's pick; dict order comes from the shuffle.
            subject = next(iter(queues))
        else:
            # Prefer the most overdue subject, but don't repeat the last one
            # while another subject still has questions.
            subject = max((s for s in queues if s != previous), key=credit.get, default=previous)
        credit[subject] -= total
        ordered.append(queues[subject].popleft())
        if not queues[subject]:
            del queues[subject]
        previous = subject
    return ordered


def pick(day):
    questions = pool()
    offset = (day - START).days
    # Keep replays of posts sent before the subject rotation began unchanged.
    if offset >= 0:
        questions = rotate_subjects(questions)
    return questions[offset % len(questions)]


def site_url():
    return (load('data/site-settings.json', {}).get('site_url') or 'https://sathiyarajs.github.io/gate-pyq/').rstrip('/') + '/'


def label(q):
    paper = re.match(r'CS-(\d{4})(?:-S(\d+))?$', q['paper_id'])
    number = re.sub(r'^GFG', '', str(q.get('printed_question_number') or q['source_question_number']))
    return f"GATE CSE {paper.group(1)}{' Set ' + paper.group(2) if paper.group(2) else ''} · Q{number}"


def escape(text):
    return str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def caption(q, url, poll=False):
    title = q.get('question_title') if q.get('question_title') and q['question_title'] != q['question_id'] else ''
    lines = [f"📘 <b>Question of the day</b> · {escape(label(q))}", f"{escape(q['subject_title'])} › {escape(q['topic_title'])}"]
    if title: lines.append(f"<i>{escape(title)}</i>")
    lines += ['', 'Answer in the poll below, then open the full solution:' if poll else 'Try it first, then open the answer and full solution:', url]
    return '\n'.join(lines)


def image_png(q):
    """The question's original image(s) as one PNG (two parts are stacked)."""
    from PIL import Image
    parts = [Image.open(ROOT / 'site-assets/q' / f).convert('RGB') for f in q['images']]
    width = max(p.width for p in parts); canvas = Image.new('RGB', (width, sum(p.height for p in parts)), 'white')
    y = 0
    for p in parts: canvas.paste(p, (0, y)); y += p.height
    buffer = io.BytesIO(); canvas.save(buffer, 'PNG', optimize=True)
    return buffer.getvalue()


def single_answer(q):
    key = str(q['official_answer'])
    return key if q['kind'] == 'MCQ' and re.fullmatch(r'[A-D]', key) else None


def call(token, method, fields, files=None):
    boundary = uuid.uuid4().hex; body = io.BytesIO()
    for name, value in fields.items():
        body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, (filename, data, mime) in (files or {}).items():
        body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n'.encode())
        body.write(data); body.write(b'\r\n')
    body.write(f'--{boundary}--\r\n'.encode())
    request = urllib.request.Request(f'https://api.telegram.org/bot{token}/{method}', data=body.getvalue(),
                                     headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SystemExit(f'Telegram {method}: HTTP {e.code} {e.read()[:300]!r}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--date', help='YYYY-MM-DD (default: today in India)')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    day = datetime.date.fromisoformat(args.date) if args.date else datetime.datetime.now(IST).date()
    q = pick(day); url = f"{site_url()}q/{q['question_id']}/"; answer = single_answer(q); text = caption(q, url, poll=bool(answer))
    # Secrets pasted from a phone often carry a trailing newline or spaces.
    token, chat = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip(), os.environ.get('TELEGRAM_CHAT_ID', '').strip()
    if token and not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
        raise SystemExit('TELEGRAM_BOT_TOKEN does not look like a bot token (digits, a colon, then letters); copy it again from @BotFather')
    if chat and not re.fullmatch(r'@[A-Za-z0-9_]{5,}|-?\d+', chat):
        raise SystemExit('TELEGRAM_CHAT_ID should be the channel username with @ (e.g. @gatecsdaily) or a numeric chat id')
    if args.dry_run or not (token and chat):
        out = Path(os.environ.get('RUNNER_TEMP', '/tmp')) / f"{q['question_id']}.png"; out.write_bytes(image_png(q))
        print(('Dry run' if args.dry_run else 'TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set; nothing posted') + f" for {day}:\n{text}\nimage: {out}\npoll answer: {answer or 'none'}")
        return
    call(token, 'sendPhoto', {'chat_id': chat, 'caption': text, 'parse_mode': 'HTML'}, {'photo': (f"{q['question_id']}.png", image_png(q), 'image/png')})
    if answer:
        letters = ['A', 'B', 'C', 'D']
        call(token, 'sendPoll', {'chat_id': chat, 'question': f"Your answer? ({label(q)})", 'options': json.dumps(letters), 'type': 'quiz',
                                 'correct_option_id': str(letters.index(answer)), 'is_anonymous': 'true',
                                 'explanation': f"Official answer: {answer}. Full solution on {site_url().split('//')[1].rstrip('/')}"[:200]})
    print(f"Posted {q['question_id']} for {day}")


if __name__ == '__main__':
    main()
