"""Text and tables computed from the question data: paper analyses and subject/topic intros.

Everything here is counted from data/questions.json and the reviewed groupings; nothing is
estimated or written by hand, so the pages stay correct when a new year is imported.
"""
import collections, itertools

FIRST_MARKS_YEAR = 2003  # every question from 2003 on has its marks recorded
COMPARE_YEARS = 10       # a paper is compared with the papers of the ten years before it


def _num(value):
    """12.0 -> '12', 12.345 -> '12.3'."""
    return str(int(round(value))) if abs(value - round(value)) < 0.05 else f'{value:.1f}'


def _join(items):
    items = list(items)
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


def _plural(n, word, plural=None):
    return f'{n} {word if n == 1 else (plural or word + "s")}'


def marks_shares(questions):
    """Marks per 100 marks of each paper from 2003 on (150-mark papers scale to 100).

    Returns (marked, by_paper, by_subject, by_topic): marked is [(paper_id, year)] oldest first;
    by_paper is {paper_id: {subject: share}}; by_subject is {subject: {paper_id: share}};
    by_topic is {(subject, topic): {paper_id: share}}.
    """
    papers = {q['paper_id']: q['year'] for q in questions if q['year'] >= FIRST_MARKS_YEAR}
    missing = {q['paper_id'] for q in questions if q.get('marks') is None}
    total = collections.Counter()
    for q in questions:
        if q['paper_id'] in papers and q['paper_id'] not in missing: total[q['paper_id']] += q['marks']
    by_paper = collections.defaultdict(collections.Counter)
    by_subject = collections.defaultdict(collections.Counter); by_topic = collections.defaultdict(collections.Counter)
    for q in questions:
        p = q['paper_id']
        if not total.get(p): continue
        share = 100 * q['marks'] / total[p]
        by_paper[p][q['subject_dir']] += share; by_subject[q['subject_dir']][p] += share; by_topic[(q['subject_dir'], q['topic'])][p] += share
    marked = sorted(((p, papers[p]) for p in total if total[p]), key=lambda r: (r[1], r[0]))
    return marked, by_paper, by_subject, by_topic


def paper_analysis(paper, qs, questions, titles, topic_titles, shares, label):
    """The numbers and summary for one paper's analysis page."""
    year = paper['year']
    marks_known = all(q.get('marks') is not None for q in qs)
    total_marks = sum(q['marks'] for q in qs) if marks_known else None
    paper_year = {q['paper_id']: q['year'] for q in questions}; question_year = {q['question_id']: q['year'] for q in questions}
    earlier = [p for p, y in paper_year.items() if year - COMPARE_YEARS <= y < year and p in shares]
    rows = []
    for s in sorted({q['subject_dir'] for q in qs}):
        sq = [q for q in qs if q['subject_dir'] == s]
        marks = sum(q['marks'] for q in sq) if marks_known else None
        share = shares.get(paper['paper_id'], {}).get(s)
        usual = sum(shares[p].get(s, 0) for p in earlier) / len(earlier) if earlier and share is not None else None
        rows.append(dict(slug=s, title=titles[s], count=len(sq), marks=marks, marks_text=_num(marks) if marks is not None else '', share=share, usual=usual,
                         share_text=_num(share) if share is not None else '', usual_text=_num(usual) if usual is not None else '',
                         diff=(share - usual) if usual is not None else None))
    rows.sort(key=lambda r: (-(r['marks'] if r['marks'] is not None else r['count']), r['title']))
    types = collections.Counter(q['display_type'] for q in qs)
    type_marks = collections.Counter()
    if marks_known:
        for q in qs: type_marks[q['display_type']] += q['marks']
    by_marks = collections.Counter(q['marks'] for q in qs if q.get('marks') is not None)
    topic_marks = collections.Counter()
    for q in qs:
        if q['topic'] in ('unreviewed', 'other') or (q['subject_dir'], q['topic']) not in topic_titles: continue
        topic_marks[(q['subject_dir'], q['topic'])] += q['marks'] if marks_known else 1
    top_topics = [dict(subject=s, topic=t, title=topic_titles[(s, t)], subject_title=titles[s], value=v, text=_num(v))
                  for (s, t), v in topic_marks.most_common(8)]
    repeats = []
    for q in qs:
        before = [o for o in q.get('also') or [] if question_year.get(o['url'].split('/')[1], year) < year]
        if before: repeats.append(dict(q=q, before=before))
    disputed = [q for q in qs if q['discrepancy_ids']]
    official = sum(1 for q in qs if q.get('official_answer') is not None)
    off = sum(1 for q in qs if q.get('off_syllabus'))

    unit = 'marks' if marks_known else 'questions'
    lead = [f"{label} had {_plural(len(qs), 'question')}" + (f" for {_num(total_marks)} marks." if marks_known else '.')]
    value = lambda r: r['marks'] if marks_known else r['count']
    heavy, taken = [], 0
    for v, group in itertools.groupby(rows, key=value):  # rows are sorted heaviest first; ties stay together
        names = [r['title'] for r in group]
        if len(names) == 1: heavy.append(f"{names[0]} ({_num(v)} {unit})")
        elif len(names) <= 6: heavy.append(f"{_join(names)} ({_num(v)} {unit} each)")
        else: heavy.append(f"{len(names)} subjects with {_num(v)} {unit} each")
        taken += len(names)
        if taken >= 3: break
    lead.append(f"The heaviest {'subject was' if taken == 1 else 'subjects were'} {'; then '.join(heavy)}.")
    if len(earlier) < 3:
        earlier = []  # too few earlier papers with recorded marks to call anything usual
        for r in rows: r['usual'] = r['diff'] = None; r['usual_text'] = ''
    compared = [r for r in rows if r['diff'] is not None and abs(r['diff']) >= 3]
    if compared:
        span = sorted(paper_year[p] for p in earlier)
        fmt = lambda r: f"{r['title']} ({_num(r['share'])} against a usual {_num(r['usual'])} per 100 marks)"
        up = [fmt(r) for r in sorted(compared, key=lambda r: -r['diff']) if r['diff'] > 0][:2]
        down = [fmt(r) for r in sorted(compared, key=lambda r: r['diff']) if r['diff'] < 0][:2]
        parts = ([f"{_join(up)} carried more than usual"] if up else []) + ([f"{_join(down)} carried less"] if down else [])
        lead.append(f"Against the previous {_plural(len(earlier), 'paper')} ({span[0]}–{span[-1]}), " + ', while '.join(parts) + '.')
    if repeats:
        lead.append(f"{_plural(len(repeats), 'question')} repeated an earlier GATE question, with the same or different numbers.")
    if disputed:
        lead.append(f"{_plural(len(disputed), 'question')} {'carries' if len(disputed) == 1 else 'carry'} a note on the answer key, the wording or an unstated assumption, explained with the answer.")
    return dict(rows=rows, total_marks=_num(total_marks) if marks_known else None, marks_known=marks_known, count=len(qs),
                types=[dict(name=t, count=n, marks=_num(type_marks[t]) if marks_known else None) for t, n in types.most_common()],
                by_marks=[dict(marks=_num(m), count=n) for m, n in sorted(by_marks.items())],
                top_topics=top_topics, repeats=repeats, disputed=disputed, official=official, off=off,
                compared_with=len(earlier), summary=' '.join(lead), unit=unit)


def collection_intro(qs, title, subject_title, papers, label_of, marked, shares, kind, topic_rows=None):
    """Two or three sentences about a subject or topic, counted from its questions.

    marked: [(paper_id, year)] for papers from 2003 on with every question's marks recorded, oldest first.
    shares: {paper_id: marks this subject or topic carried, per 100 marks of that paper}.
    """
    if not qs: return ''
    years = sorted({q['year'] for q in qs}); in_papers = {q['paper_id'] for q in qs}
    where = f"{title} ({subject_title})" if kind == 'topic' else title
    newest = max(qs, key=lambda q: (q['year'], q['paper_id']))
    text = [f"GATE CSE has asked {_plural(len(qs), 'question')} on {where} from {years[0]} to {years[-1]}, in {len(in_papers)} of the {len(papers)} papers; the most recent is in {label_of(newest['paper_id'])}."]
    if marked:
        latest = marked[-1][1]
        recent = [p for p, y in marked if y > latest - 5]; since = [p for p, _ in marked]
        avg = lambda ids: sum(shares.get(i, 0) for i in ids) / len(ids)
        text.append(f"In the last five years it carried {_num(avg(recent))} marks per 100-mark paper on average, against {_num(avg(since))} since {FIRST_MARKS_YEAR}.")
    types = collections.Counter(q['display_type'] for q in qs if q['year'] >= 2014 and q['display_type'] in ('MCQ', 'MSQ', 'NAT'))
    if kind == 'topic' and types:
        text.append('Since 2014 the questions have been ' + _join(f"{n} {t}" for t, n in types.most_common()) + '.')
    if kind == 'subject' and topic_rows:
        text.append('The most-asked topics are ' + _join(f"{t} ({n})" for t, n in topic_rows[:4]) + '.')
    return ' '.join(text)


# Topics whose questions moved to another subject's topic when the syllabus was regrouped. For ranking and
# trends they count as the topic they moved to, so a move does not look like a topic fading away.
TOPIC_MOVES = {('12-discrete-mathematics', 'probability'): ('13-other-topics', 'probability-statistics')}


def important_topics(marked, topic_share, titles, topic_titles, off, recent_years=5, long_years=10):
    """Topics ranked by the marks they carried in recent papers, with trend and how often they appear.

    Only topics in the current syllabus (not in `off`), and no catch-all "other"/"unreviewed" groups.
    """
    if not marked: return None
    latest = marked[-1][1]
    recent = [p for p, y in marked if y > latest - recent_years]
    older = [p for p, y in marked if latest - long_years < y <= latest - recent_years]
    longp = recent + older
    avg = lambda shares, ids: sum(shares.get(p, 0) for p in ids) / len(ids) if ids else 0
    merged = collections.defaultdict(collections.Counter)
    for key, shares in topic_share.items():
        merged[TOPIC_MOVES.get(key, key)].update(shares)
    rows = []
    for (s, t), shares in merged.items():
        if (s, t) in off or t in ('other', 'unreviewed') or (s, t) not in topic_titles: continue
        r, o, l = avg(shares, recent), avg(shares, older), avg(shares, longp)
        asked = sum(1 for p in recent if shares.get(p, 0) > 0)
        if not l: continue
        big = max(r, o) >= 1  # under a mark a paper either way, a change is noise
        trend = 'rising' if older and big and r - o >= 0.5 and r >= 1.25 * o else ('falling' if older and big and o - r >= 0.5 and r <= 0.8 * o else 'steady')
        rows.append(dict(subject=s, topic=t, title=topic_titles[(s, t)], subject_title=titles[s], recent=r, older=o, long=l,
                         recent_text=_num(r), long_text=_num(l), older_text=_num(o), asked=asked, trend=trend))
    rows.sort(key=lambda r: (-r['recent'], -r['long'], r['title']))
    for i, r in enumerate(rows, 1): r['rank'] = i
    first_recent = min(y for p, y in marked if p in recent); first_long = min(y for p, y in marked if p in longp)
    top10 = sum(r['recent'] for r in rows[:10])
    always = [r for r in rows if r['asked'] == len(recent)]
    rising = [r for r in rows if r['trend'] == 'rising'][:6]
    falling = sorted((r for r in rows if r['trend'] == 'falling'), key=lambda r: r['recent'] - r['older'])[:6]
    summary = (f"Across the {len(recent)} GATE CSE papers from {first_recent} to {latest}, the ten heaviest topics carried {_num(top10)} of every 100 marks. "
               f"{_plural(len(always), 'topic')} appeared in every one of those papers" + (f", led by {_join(r['title'] for r in always[:3])}" if always else '') + '. '
               + (f"Rising compared with {first_long}–{first_recent - 1}: {_join(r['title'] for r in rising[:3])}." if rising else ''))
    return dict(rows=rows, recent_papers=len(recent), long_papers=len(longp), first_recent=first_recent, first_long=first_long, latest=latest,
                next_year=latest + 1, top10=_num(top10), always=always, rising=rising, falling=falling, summary=summary.strip())
