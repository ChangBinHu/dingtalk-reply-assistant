"""Bounded read-only source expansion. Never use excerpts as patch inputs."""
import hashlib
from pathlib import Path
import re
from collections import defaultdict
from .analysis import source_files, SECRET
from .chat_knowledge import SENSITIVE

DEFINITION = re.compile(r'(?m)^\s*(?:func\s+(?:\([^\n)]*\)\s*)?|(?:type|class|def|function|interface|struct|fn)\s+)(\w+)')
REFERENCE = re.compile(r'\b([A-Za-z_]\w{2,})\s*(?=\(|\{|\b[A-Z])|\.([A-Z]\w{2,})')
LIMIT = 80000


class Sources(dict):
    def __init__(self):
        super().__init__()
        self.hashes = {}
        self.visible = {}


def linked_sources(root, excerpts, terms, cancelled):
    files, definitions, seeds = {}, defaultdict(list), defaultdict(list)
    for hit in excerpts:
        seeds[hit['path']].append((hit['start'], hit['end']))
    symbols = set(re.findall(r'[a-zA-Z_]\w{2,}', ' '.join(t for t in terms if isinstance(t,str)),re.ASCII))
    objects = [re.escape(t) for t in sorted(symbols) if len(t)>=3][:60]
    exact = re.compile(r'(?i)(?:yaml|json|toml|mapstructure):"('+'|'.join(sorted(objects))+r')(?:,|")') if objects else None
    priority = defaultdict(list)
    budget = 50_000_000
    for path in source_files(root):
        if cancelled():
            raise RuntimeError('处理已取消')
        rel = path.relative_to(root).as_posix()
        if budget <= 0 and rel not in seeds:
            continue
        raw = path.read_bytes()
        budget -= len(raw)
        try:
            text = raw.decode()
        except UnicodeError:
            continue
        if any(ord(c)<32 for c in rel) or '\0' in text or SENSITIVE.search(text) or SECRET.search(text):
            continue
        files[rel] = text
        if exact:
            for hit in exact.finditer(text):
                if len(priority[rel])>=6:
                    break
                line=text.count('\n',0,hit.start())+1
                priority[rel].append((line-12,line+14))
        for match in DEFINITION.finditer(text):
            definitions[match[1]].append((rel, match.start(1)))

    selected = Sources()
    remaining = LIMIT-14000

    def include(rel, spans, cap):
        nonlocal remaining
        if rel not in files or rel in selected or remaining < 1000 or len(selected)>=19:
            return ''
        text = files[rel]
        lines = text.splitlines()
        if len(text)>min(cap,remaining):
            # Blank skipped lines to preserve original line numbers.
            keep=set()
            for start,end in spans:
                keep.update(range(max(1,start),min(len(lines),end)+1))
            clipped='\n'.join(line if i in keep else '' for i,line in enumerate(lines,1)).rstrip()
            if len(clipped)>min(cap,remaining):
                keep={i for start,end in spans[:2] for i in range(start,min(start+28,end)+1)}
                clipped='\n'.join(line if i in keep else '' for i,line in enumerate(lines,1)).rstrip()
            if not clipped or len(clipped)>min(cap,remaining):
                return ''
            text=clipped
        selected[rel]=text
        selected.hashes[rel]=hashlib.sha256(files[rel].encode()).digest()
        selected.visible[rel]={i for i,s in enumerate(text.splitlines(),1) if s.strip()}
        remaining-=len(text)
        return text

    def refs(text):
        return {a or b for a,b in REFERENCE.findall(text)}

    for rel,raw,schema in schema_sources(root,exact,symbols):
        if len(schema)>8000 or len(selected)>=3:
            continue
        selected[rel]=schema
        selected.hashes[rel]=hashlib.sha256(raw).digest()
        selected.visible[rel]={i for i,s in enumerate(schema.splitlines(),1) if s}
        remaining-=len(schema)
    frontier=set(symbols)
    routes=re.findall(r'/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)+',' '.join(t for t in terms if isinstance(t,str)))
    def order(rel):
        body=files.get(rel,'')
        return (rel.endswith('_test.go'), not any(route in body for route in routes))
    for rel in sorted(seeds,key=order):
        spans=seeds[rel]
        if remaining<56000 or len(selected)>=8:
            break
        frontier.update(refs(include(rel,spans,9500)))

    # Prefer package-qualified references and reverse HTTP registrations before
    # spending the budget on ambiguous symbols or same-name test helpers.
    for rel,spans in go_neighbors(files,definitions,selected):
        frontier.update(refs(include(rel,spans,7000)))
    for rel,spans in sorted(priority.items(), key=lambda row:-len(row[1]))[:4]:
        frontier.update(refs(include(rel,spans,9000)))
    visited=set()
    for _ in range(2):
        next_refs=set()
        for name in sorted(frontier-visited,key=lambda n:(n not in symbols,len(definitions.get(n,())),n)):
            visited.add(name)
            locations=definitions.get(name,())
            if len(locations)>4:
                continue
            for rel,pos in locations:
                line=files[rel].count('\n',0,pos)+1
                next_refs.update(refs(include(rel,[(line-5,line+100)],8500)))
        frontier=next_refs
    for rel,spans in seeds.items():
        include(rel,spans,12000)
    return selected


def schema_sources(root, exact, symbols):
    """Project only matching Go type declarations and tags, never defaults or comments."""
    if not exact:
        return
    field = re.compile(r'^\s*(\w+\s+[\w.*\[\]]+\s+`(?:yaml|json|toml|mapstructure):"[\w.,-]+"`)(?:\s*//.*)?\s*$')
    declaration = re.compile(r'^\s*((?:type\s+)?\w+\s+struct\s*\{)\s*$')
    for folder in ('config','conf','configs'):
        directory=root/folder
        if directory.is_symlink() or not directory.is_dir():
            continue
        for path in sorted(directory.glob('*.go'))[:60]:
            if path.name.startswith('.') or path.is_symlink() or not path.is_file() or path.stat().st_size>256000:
                continue
            if not path.resolve().is_relative_to(root):
                continue
            raw=path.read_bytes()
            lines=raw.decode(errors='replace').splitlines()
            shown=['']*len(lines)
            header=None
            for i,line in enumerate(lines):
                start=declaration.fullmatch(line)
                if start:
                    header=(i,start[1])
                if line.strip().startswith('}'):
                    header=None
                row=field.fullmatch(line)
                if header and row and (exact.search(row[1]) or any(re.search(r'(?i)\b'+re.escape(k),header[1]) for k in symbols if len(k)>=3)):
                    shown[header[0]]=header[1]
                    shown[i]=row[1]
            if any(shown):
                yield path.relative_to(root).as_posix(),raw,'\n'.join(shown).rstrip()


PACKAGE = re.compile(r'(?m)^package\s+(\w+)')
IMPORT = re.compile(r'(?m)^[ \t]*(?:import[ \t]+)?(?:(\w+)[ \t]+)?"([\w./-]+)"')
QUALIFIED = re.compile(r'\b(\w+)\.([A-Z]\w+)')
ROUTE = re.compile(r'\.(?:GET|POST|PUT|DELETE|PATCH|Any|Handle)\s*\([^\n]*?\b(\w+)\.(\w+)\b')
FUNCTION = re.compile(r'(?m)^func\s+(\w+)\s*\(')


def go_neighbors(files,definitions,selected):
    """Follow local Go package references and router callers without executing Go."""
    queue=[p for p in selected if p in files and p.endswith('.go') and not p.endswith('_test.go')]
    if not queue:
        return
    handlers=set()
    for rel in queue:
        package=PACKAGE.search(files[rel])
        if package:
            handlers.update((package[1],name) for name in FUNCTION.findall(selected[rel]))
    for rel,body in files.items():
        if not rel.endswith('.go') or rel.endswith('_test.go'):
            continue
        for route in ROUTE.finditer(body):
            if route.groups() not in handlers:
                continue
            line=body.count('\n',0,route.start())+1
            yield rel,[(line-12,line+12)]
            callers=FUNCTION.findall(body[:route.start()])
            if callers:
                for path,offset in registrations(files,rel,callers[-1]):
                    yield path,[(offset-16,offset+10)]
            break

    seen=set()
    for depth in range(3):
        following=[]
        targets={}
        for rel in queue:
            if rel in seen or rel not in selected:
                continue
            seen.add(rel)
            imports={alias or name.split('/')[-1]:name for alias,name in IMPORT.findall(files[rel])}
            for package,name in QUALIFIED.findall(selected[rel]):
                module=imports.get(package)
                if not module:
                    continue
                for path,pos in definitions.get(name,()):
                    parent=Path(path).parent.as_posix()
                    if not (module==parent or module.endswith('/'+parent)) or path.endswith('_test.go'):
                        continue
                    line=files[path].count('\n',0,pos)+1
                    targets.setdefault(path,[]).append((line-3,line+42))
        # Reserve space for embedded types before moving on to utility functions.
        def priority(path):
            return not re.search(r'(?m)^type +\w+ +(?:struct|string|int|uint)',files[path])
        for path in sorted(targets,key=priority)[:(6 if depth==0 else 5)]:
            spans=targets[path]
            yield path,spans[:4]
            following.append(path)
        queue=following


def registrations(files,rel,name):
    pattern=re.compile(r'\b'+re.escape(name)+r'\s*\(')
    for path,text in files.items():
        if path==rel or not path.endswith('.go') or path.endswith('_test.go'):
            continue
        if name not in text or Path(path).parent!=Path(rel).parent:
            continue
        match=pattern.search(text)
        if match:
            yield path,text.count('\n',0,match.start())+1


def supplement(root, selected, missing, cancelled):
    """Resolve bounded follow-up terms inside the same authorized tree only."""
    from .analysis import collect_evidence
    terms=[]
    for item in missing[:8]:
        terms.extend(re.findall(r'[A-Za-z_][A-Za-z_0-9]{3,63}|[\u4e00-\u9fff]{2,10}',item[:300]))
    terms=list(dict.fromkeys(terms))[:12]
    if not terms or cancelled():
        return {}
    remaining=min(18000,LIMIT-sum(map(len,selected.values())))
    if remaining<500:
        return {}
    hits=collect_evidence(root,terms)
    allowed={path.relative_to(root).as_posix():path for path in source_files(root)}
    added={}
    for hit in hits:
        rel=hit['path']
        if cancelled() or len(added)>=5 or len(selected)>=24:
            break
        if rel in selected or rel not in allowed or any(ord(c)<32 for c in rel):
            continue
        path=allowed[rel]
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            continue
        raw=path.read_bytes()
        try:
            text=raw.decode()
        except UnicodeError:
            continue
        if '\0' in text or SENSITIVE.search(text) or SECRET.search(text):
            continue
        lines=text.splitlines()
        keep={i:s for i,s in enumerate(lines,1) if hit['start']<=i<=hit['end'] and s.strip()}
        if not keep or not any(t.lower() in '\n'.join(keep.values()).lower() for t in terms):
            continue
        excerpt='\n'.join(keep.get(i,'') for i in range(1,max(keep)+1))
        if len(excerpt)>remaining:
            continue
        remaining-=len(excerpt)
        selected[rel]=excerpt
        selected.hashes[rel]=hashlib.sha256(raw).digest()
        selected.visible[rel]=set(keep)
        added[rel]='\n'.join(f'{i}: {s}' for i,s in keep.items())
    return added
