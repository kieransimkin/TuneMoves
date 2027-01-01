# Producer reference from Gobshite PR #146, Git blob 6ef891ec037c4473ec9e24adc30b747ddc4850de.
# Keep the wire schema and conformance semantics synchronized with Gobshite.
"""Dependency-free consumer reference for the optional scoped annotation contract.

This checks metadata consistency, not live rights, audio bytes or independent
phonetic accuracy. Use the existing manifest/registry revalidation separately.
"""
import hashlib
import json
import re
import unicodedata

SCHEMA='gobshite.scoped-review-annotations.v1'
VIEW='gobshite.clip-relative-review-annotations.v1'
OPTIONS={
    'background':('clean','noise-present','uncertain'),
    'overlap':('absent','present','uncertain'),
    'music':('absent','present','uncertain'),
    'clipping':('not-audible','audible','uncertain'),
    'clarity':('clear','impaired','uncertain'),
}


def require(condition):
    if not condition:
        raise ValueError('Invalid scoped annotation contract')


def exact(value,keys):
    return isinstance(value,dict) and set(value)==set(keys.split())


def pin(value):
    return isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value) is not None


def integer(value,lo,hi=2**53-1):
    return type(value) is int and lo<=value<=hi


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
        separators=(',',':'),allow_nan=False).encode()).hexdigest()


def label(value,limit):
    return (isinstance(value,str) and bool(value) and
        len(value.encode('utf-16-le'))<=2*limit and
        not any(c.isspace() or unicodedata.category(c)=='Cc' for c in value))


def annotation_view(entry):
    """Return a clip-relative evidence view, or None for legacy entries.

    Staged word/phone labels never become final-transcript alignment.
    The input is unchanged; provenance digests still name the full records.
    """
    record=entry['record']
    if 'review_annotations' not in record:
        return None
    a=record['review_annotations']
    require(exact(a,'schema bundle_sha256 binding revisions coordinate_system sample_rate scope applies_to words acoustic_intervals phone_boundaries_independently_verified acoustic_scores_calibrated training_authorized'))
    require(a['schema']==SCHEMA and a['coordinate_system']=='absolute-native-source-frames'
        and a['applies_to']=='staged-transcript' and a['phone_boundaries_independently_verified'] is False
        and a['acoustic_scores_calibrated'] is False and a['training_authorized'] is False)
    require(pin(a['bundle_sha256']) and pin(entry['id']) and digest(record)==entry['id']
        and pin(entry['review_sha256']) and digest(entry['review'])==entry['review_sha256'])
    source,candidate,audio=record['source'],record['candidate'],entry['audio']
    start,end=candidate['start'],candidate['end']
    rate=source['rate']
    require(integer(source['start'],0) and integer(source['end'],source['start']+1)
        and integer(start,source['start'],source['end']-1) and integer(end,start+1,source['end'])
        and integer(rate,8000,192000) and integer(a['sample_rate'],rate,rate)
        and integer(audio['sample_rate'],rate,rate) and integer(audio['frames'],end-start,end-start)
        and isinstance(a['scope'],list) and len(a['scope'])==2
        and integer(a['scope'][0],start,start) and integer(a['scope'][1],end,end))
    b=a['binding']
    require(exact(b,'item_id prepared_sha256 observation_sha256 frames source_start')
        and all(pin(b[k]) for k in ('item_id','prepared_sha256','observation_sha256'))
        and b['observation_sha256']==record['observations']['observation_sha256']
        and integer(b['source_start'],source['start'],source['start'])
        and integer(b['frames'],source['end']-source['start'],source['end']-source['start']))
    require(exact(a['revisions'],'transcript acoustic phonetic'))
    for r in a['revisions'].values():
        require(exact(r,'sha256 revision') and pin(r['sha256']) and integer(r['revision'],1))
    words=a['words']
    require(isinstance(words,list) and 1<=len(words)<=300)
    cursor=start
    previous=-1
    total=0
    local=[]
    expected=[]
    for w in words:
        require(exact(w,'bundle_word_index text start end phones')
            and integer(w['bundle_word_index'],previous+1,299)
            and label(w['text'],120) and integer(w['start'],cursor,end-1)
            and integer(w['end'],w['start']+1,end)
            and isinstance(w['phones'],list) and 1<=len(w['phones'])<=64)
        previous,cursor=w['bundle_word_index'],w['end']
        total+=len(w['phones'])
        require(total<=1000)
        phone_cursor=w['start']
        phones=[]
        for p in w['phones']:
            require(exact(p,'phone start end') and label(p['phone'],64)
                and integer(p['start'],phone_cursor,phone_cursor)
                and integer(p['end'],phone_cursor+1,w['end']))
            phone_cursor=p['end']
            phones.append(dict(phone=p['phone'],start=p['start']-start,end=p['end']-start))
        require(phone_cursor==w['end'])
        local.append(dict(bundle_word_index=previous,text=w['text'],start=w['start']-start,end=w['end']-start,phones=phones))
        expected.append((w['text'],w['start'],w['end'],[p['phone'] for p in w['phones']]))
    evidence=record['reviewed_candidate_evidence']['words']
    require(isinstance(evidence,list) and len(evidence)==len(words)
        and expected==[(w['text'],w['start'],w['end'],w['phones']) for w in sorted(evidence,key=lambda w:w['start'])]
        and ' '.join(w['text'] for w in words)==candidate['text'])
    intervals=a['acoustic_intervals']
    require(isinstance(intervals,list) and 1<=len(intervals)<=12)
    cursor=start
    clear=0
    first,last=words[0]['start'],words[-1]['end']
    listening=[]
    for r in intervals:
        require(isinstance(r,dict) and set(r)==set(OPTIONS)|{'start','end'}
            and integer(r['start'],cursor,end-1) and integer(r['end'],r['start']+1,end)
            and all(r[k] in values for k,values in OPTIONS.items()))
        cursor=r['end']
        if all(r[k]==values[0] for k,values in OPTIONS.items()):
            clear+=max(0,min(last,r['end'])-max(first,r['start']))
        listening.append({**r,'start':r['start']-start,'end':r['end']-start})
    require(clear==last-first)
    require(entry['review']['decision']=='approved' and isinstance(entry['review']['transcript'],str))
    return dict(schema=VIEW,clip_id=entry['id'],source_scope=[start,end],sample_rate=rate,
        coordinate_system='clip-relative-native-frames',staged_transcript=candidate['text'],
        final_transcript_matches=entry['review']['transcript']==candidate['text'],
        bundle_sha256=a['bundle_sha256'],revisions={k:dict(v) for k,v in a['revisions'].items()},
        staged_words=local,acoustic_intervals=listening,phone_boundaries_independently_verified=False,
        acoustic_scores_calibrated=False,training_authorized=False)
