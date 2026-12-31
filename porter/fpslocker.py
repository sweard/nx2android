# 60 fps from the community's FPSLocker configs (`porter port --fps60`): masagrator's FPSLocker-Warehouse keeps, per game build, the memory writes that lift a game's
# own frame limit on a Switch (FORMAT.md there). The port fetches the one config of the build it packs, and converts it for the host:
#   ALL_FPS write / evaluate_write / compare / evaluate_compare at MAIN addresses → fpslock.tsv in the data pack, which hle_fpslock.c reads at launch (DM_FPS_LOCKS) and
#     writes into game memory on every present, as it does its own rows. The expressions depend only on the frame rate target, so they are evaluated here for 30 and 60 or the exact profile rates
#   MASTER_WRITE bytes → CUTS of a patches file for the rewriter (patch_nso.py DM_PATCHES_EXTRA), with the original bytes taken from the game's main
#   Reviewed scalar variables and paired ADRP/ADD address references use a separate, writable page in main.
#   block timing: dropped (it switches off FPSLocker's own frame delay, which the host does not have)
# A config outside the reviewed subset (arbitrary assembly, HEAP / ALIAS addresses, refresh_rate) is refused whole: its entries work together, and half of them
# can leave the game worse off than at 30 fps. Of the 1,462 configs on 2026-10-28, 1,160 convert.
# The warehouse has no license: its configs are fetched for the player's own build at port time and never kept in the repository.
import ast, hashlib, math, re, struct, urllib.error, urllib.request
from pathlib import Path

RAW = 'https://raw.githubusercontent.com/masagrator/FPSLocker-Warehouse/v4/SaltySD/plugins/FPSLocker/patches/{tid}/{bid}.yaml'
TARGETS = (30, 60)
REFRESH = 60   # the display rate FPS_LOCK_TARGET compares with (the host presents at 60 Hz)
TYPES = {'int8': 'b', 'int16': 'h', 'int32': 'i', 'int64': 'q', 'uint8': 'B', 'uint16': 'H', 'uint32': 'I', 'uint64': 'Q', 'float': 'f', 'double': 'd'}
OPS = ('<', '<=', '>', '>=', '==', '!=')


class Refused(Exception): pass


def url(title_id, build_id): return RAW.format(tid=title_id.upper(), bid=build_id[:16].upper())


def fetch(title_id, build_id, timeout=30):
    """The config of this build as text, None when the warehouse has none (HTTP 404). Other errors (no network) raise OSError"""
    try:
        with urllib.request.urlopen(urllib.request.Request(url(title_id, build_id), headers={'User-Agent': 'nx2android'}), timeout=timeout) as r: return r.read().decode('utf-8-sig')
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise


def nso_image(path):
    """main's memory image (text, ro, data at their offsets; no bss) and its build ID (32 hex digits), as patch_nso.py reads it"""
    import lz4.block
    d = Path(path).read_bytes()
    if d[:4] != b'NSO0': raise Refused(f'{path} is not an NSO')
    flags = struct.unpack_from('<I', d, 0xc)[0]; segs = [struct.unpack_from('<III', d, 0x10 + i * 0x10) for i in range(3)]; csz = struct.unpack_from('<III', d, 0x60)
    img = bytearray(segs[2][1] + segs[2][2])
    for i, (fo, mo, sz) in enumerate(segs):
        raw = d[fo:fo + csz[i]]
        img[mo:mo + sz] = lz4.block.decompress(raw, uncompressed_size=sz) if flags >> i & 1 else raw
    return bytes(img), d[0x40:0x50].hex()


# ---- expressions (TinyExpr's syntax: ^ is a power) over FORMAT.md's globals ----
def globals_for(t):
    return {'FPS_TARGET': t, 'FRAMETIME_TARGET': 1000 / t, 'VSYNC_TARGET': max(1, int(REFRESH / t)), 'FPS_LOCK_TARGET': t + 2 if t == REFRESH else t}
FUNCS = {'TruncDec': lambda v, d: math.trunc(v * 10 ** int(d)) / 10 ** int(d), 'floor': math.floor, 'ceil': math.ceil, 'abs': abs, 'sqrt': math.sqrt, 'pow': math.pow,
         'fmod': math.fmod, 'log': math.log, 'log10': math.log10, 'exp': math.exp}


def evaluate(expr, t):
    if isinstance(expr, bool): raise Refused(f'not a number: {expr!r}')
    if isinstance(expr, (int, float)): return expr
    g = globals_for(t)
    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool): return n.value
        if isinstance(n, ast.Name) and n.id in g: return g[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)): v = ev(n.operand); return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            for k, f in ((ast.Add, lambda: a + b), (ast.Sub, lambda: a - b), (ast.Mult, lambda: a * b), (ast.Div, lambda: a / b), (ast.Pow, lambda: a ** b), (ast.Mod, lambda: math.fmod(a, b))):
                if isinstance(n.op, k): return f()
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCS and not n.keywords: return FUNCS[n.func.id](*[ev(x) for x in n.args])
        raise Refused(f'expression {expr!r}: {ast.unparse(n)} is not supported')
    try: tree = ast.parse(str(expr).replace('^', '**'), mode='eval')
    except (SyntaxError, ValueError): raise Refused(f'expression {expr!r} does not parse') from None
    try: return ev(tree.body)
    except (ArithmeticError, TypeError, ValueError) as e: raise Refused(f'expression {expr!r} has no value at {t} fps: {e}') from None   # 1/0, log(-1), a wrong argument count


def values(v, kind, t, evaluated):   # the value list of an entry at target t, as numbers of its type
    out = []
    for x in (v if isinstance(v, list) else [v]):
        n = evaluate(x, t) if evaluated else x
        if isinstance(n, bool) or not isinstance(n, (int, float)): raise Refused(f'value {x!r} is not a number')
        try:
            n = float(n) if kind in ('float', 'double') else int(n)   # FPSLocker converts the double to the type as C does: integers truncated
            if isinstance(n, float) and not math.isfinite(n): raise Refused('non-finite value')
            struct.pack('<' + TYPES[kind], n)
        except (struct.error, OverflowError, ValueError): raise Refused(f'value {x!r} = {n} does not fit {kind}') from None   # (int() of an infinity or a NaN)
        out.append(n)
    return out


def known(kind): return isinstance(kind, str) and kind in TYPES   # (a YAML value can be a list, which no dict takes as a key)


def fmt(vals, kind): return ','.join(repr(v) if kind in ('float', 'double') else str(v) for v in vals)


def chain(a, what):   # [MAIN, off, …]: every offset but the last names a pointer (FORMAT.md)
    if not isinstance(a, list) or len(a) < 2: raise Refused(f'{what} {a!r}: not [MAIN, offset, …]')
    if a[0] != 'MAIN': raise Refused(f'{what} in region {a[0]}: only MAIN addresses are supported')
    if not all(isinstance(o, int) and not isinstance(o, bool) for o in a[1:]) or a[1] < 0: raise Refused(f'{what} {a!r}: offsets must be numbers, the first not negative')
    return ','.join(f'{o:#x}' if o >= 0 else f'-{-o:#x}' for o in a[1:])   # after a pointer an offset may be negative ([MAIN, …, -4]: 15 configs on 2026-10-28)


def parse(text):
    import yaml
    text = re.sub(r'(?m)([\[,]\s*):([A-Za-z_]\w*)', r'\1":\2"', text)   # asm labels (:goto1) are plain scalars to FPSLocker's parser, a syntax error to PyYAML
    try: y = yaml.safe_load(text)
    except yaml.YAMLError as e: raise Refused(f'the config does not parse: {str(e).splitlines()[0]}') from None
    if not isinstance(y, dict): raise Refused('the config is not a YAML mapping')
    return y


def reviewed_variables(y, image, sites, targets):
    """Resolve scalar declarations. Only the rewriter knows the final page address."""
    variables, rows, refs = {}, [], []
    for i, decl in enumerate(y.get('DECLARATIONS') or []):
        if not isinstance(decl, dict) or set(decl) - {'type', 'name', 'value_type', 'default_value', 'evaluate'}:
            raise Refused('unsupported variable declaration')
        name, kind = decl.get('name'), decl.get('value_type')
        if (decl.get('type') != 'variable' or kind not in ('float', 'int32', 'uint32') or
                not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', name or '') or name in variables or i >= 64):
            raise Refused('invalid or duplicate FPS variable')
        variables[name] = i * 4
        expr = decl.get('evaluate', decl.get('default_value'))
        if not isinstance(expr, (int, float, str)): raise Refused('invalid variable value')
        row = [fmt(values(expr, kind, t, 'evaluate' in decl), kind) for t in targets]
        rows.append('\t'.join([f'variable {i}', kind, f'aux:{i*4}', *row, '-']))
    pending = {}
    for e in y.get('MASTER_WRITE') or []:
        if not isinstance(e, dict) or e.get('type') != 'asm_a64': raise Refused('unreviewed instruction type')
        off, ops = e.get('main_offset'), e.get('instructions')
        if off not in sites or off + 4 > len(image) or struct.unpack_from('<I', image, off)[0] != sites[off]:
            raise Refused('FPS instruction does not match the reviewed build')
        if not isinstance(ops, list) or len(ops) != 1 or not isinstance(ops[0], list) or len(ops[0]) not in (3, 4):
            raise Refused('expected a single address instruction')
        op, reg, *args = ops[0]
        if not re.fullmatch('x([0-9]|[12][0-9]|30)', str(reg)) or reg == 'x18': raise Refused('invalid address register')
        symbol = args[-1]
        if not isinstance(symbol, str) or not symbol.startswith('$') or symbol[1:] not in variables: raise Refused('unknown FPS variable')
        if op == 'adrp' and len(args) == 1 and reg not in pending:
            pending[reg] = (symbol, off)
        elif op == 'add' and args == [reg, symbol] and reg in pending and pending[reg][0] == symbol and pending[reg][1] < off:
            del pending[reg]
        else: raise Refused('unsupported or unmatched FPS instruction')
        refs.append((off, sites[off], op, int(reg[1:]), variables[symbol[1:]]))
    if not refs or pending or len(refs) != len(sites) or {r[0] for r in refs} != sites.keys():
        raise Refused('incomplete FPS address plan')
    return rows, refs


def convert(text, image, build_id, source='', review=None):
    try: return _convert(text, image, build_id, source, review)
    except (ArithmeticError, TypeError, ValueError, struct.error) as e: raise Refused(f'malformed config: {e}') from e


def _convert(text, image, build_id, source, review):
    """The config → (fpslock.tsv text, CUTS rows [(offset, original hex, new hex, reason)]). Raises Refused naming what the host cannot do"""
    y = parse(text)
    unknown = set(y) - {'ALL_FPS', 'MASTER_WRITE', 'DECLARATIONS', 'unsafeCheck', 'Addons'}
    if unknown: raise Refused(f'unknown sections {", ".join(sorted(map(str, unknown)))}')
    targets, sites = TARGETS, {}
    if review:
        if review.build != build_id or review.method != 'warehouse': raise Refused('wrong FPS review for this build')
        targets, sites = review.rates, review.sites
        if hashlib.sha256(text.replace('\r', '').strip().encode()).hexdigest() != review.digest:
            raise Refused('Warehouse config changed since review')
    if y.get('DECLARATIONS') and not sites: raise Refused('unreviewed DECLARATIONS')
    if y.get('Addons'): raise Refused('it needs extra files (Addons)')
    for k in ('ALL_FPS', 'MASTER_WRITE'):
        if not isinstance(y.get(k) or [], list): raise Refused(f'{k} is not a list')
    rows, refs = reviewed_variables(y, image, sites, targets) if sites else ([], [])
    if review and len(rows) != review.variables: raise Refused('unexpected variable count')
    cuts = []
    for i, e in enumerate(y.get('ALL_FPS') or []):
        what = f'ALL_FPS entry {i + 1}'
        if not isinstance(e, dict): raise Refused(f'{what} is not a mapping')
        t = e.get('type')
        if t == 'block':
            if e.get('what') != 'timing': raise Refused(f'{what}: block {e.get("what")!r}')
            continue
        if t not in ('write', 'evaluate_write', 'compare', 'evaluate_compare'): raise Refused(f'{what}: type {t!r}')
        kind = e.get('value_type')
        if kind == 'refresh_rate': raise Refused(f'{what}: it sets the display rate (refresh_rate), which the host keeps at 60 Hz')
        if not known(kind): raise Refused(f'{what}: value type {kind!r}')
        ev = t.startswith('evaluate')
        v = [fmt(values(e.get('value'), kind, tg, ev), kind) for tg in targets]
        cmp = '-'
        if t.endswith('compare'):
            op, ck = e.get('compare_type'), e.get('compare_value_type')
            if op not in OPS or not known(ck): raise Refused(f'{what}: compare {op!r} {ck!r}')
            cv = values(e.get('compare_value'), ck, 60, False)
            if len(cv) != 1: raise Refused(f'{what}: compare value {e.get("compare_value")!r}')
            cmp = f'{ck} {chain(e.get("compare_address"), what)} {op} {fmt(cv, ck)}'
        rows.append('\t'.join([what, kind, chain(e.get("address"), what), *v, cmp]))
    for i, e in enumerate([] if sites else y.get('MASTER_WRITE') or []):
        what = f'MASTER_WRITE entry {i + 1}'
        if not isinstance(e, dict) or e.get('type') != 'bytes': raise Refused(f'{what}: type {e.get("type") if isinstance(e, dict) else e!r} (only bytes)')
        off, kind = e.get('main_offset'), e.get('value_type')
        if not isinstance(off, int) or isinstance(off, bool) or off < 0 or not known(kind): raise Refused(f'{what}: main_offset {off!r}, value type {kind!r}')
        new = b''.join(struct.pack('<' + TYPES[kind], n) for n in values(e.get('value'), kind, 60, False))
        if off < 0 or off + len(new) > len(image): raise Refused(f'{what}: main+{off:#x} is past main\'s image')
        old = image[off:off + len(new)]
        if old != new: cuts.append((off, old.hex(), new.hex(), f'FPSLocker-Warehouse {what}'))
    if review and cuts: raise Refused('reviewed code requires original instruction checks')
    if not rows and not cuts: raise Refused('it writes nothing the host would apply')
    head = [f'# Written by nx2android\'s porter from the FPSLocker-Warehouse config {source} (masagrator and contributors); read by hle_fpslock.c (DM_FPS_LOCKS)',
            '# entry <TAB> value type <TAB> main offsets (all but the last name a pointer) <TAB> values at 30 fps <TAB> at 60 fps <TAB> compare (type, offsets, operator, value; - = always)',
            f'build\t{build_id}']
    if review:
        if len(rows) != review.rows: raise Refused('unexpected FPS row count')
        head[1] = '# entry, type, main offsets or auxiliary byte offset, values in rates order, comparison'
        head.append('rates\t' + ','.join(map(str, targets)) + f'\t{len(rows)}')
        return '\n'.join(head + rows) + '\n', cuts, refs
    return '\n'.join(head + rows) + '\n', cuts


def cuts_file(build_id, cuts, source, refs=None):   # the CUTS as a patches file for patch_nso.py (DM_PATCHES_EXTRA)
    extra = f'FPS_AUX = {{{build_id!r}: {refs!r}}}\n' if refs else ''
    body = ''.join(f'    ({o:#x}, {a!r}, {b!r}, {w!r}),\n' for o, a, b, w in cuts)
    return f'# Written by nx2android\'s porter from {source}\nCUTS = {{{build_id!r}: [\n{body}]}}\n' + extra


def patches_py(build_id, cuts, source='', refs=None): return cuts_file(build_id, cuts, f'the FPSLocker-Warehouse config {source}: its MASTER_WRITE bytes (porter/fpslocker.py)', refs)
