#!/usr/bin/env python3
######################################################################
#  Tags and comments of a captured image, kept in an XMP sidecar file
#  <image>.xmp (the name that darktable uses). The image file itself is
#  never written to.
#
#   tags    -> dc:subject      (darktable shows them as tags)
#   comment -> dc:description  (darktable's "description")
#
#  The keyword "negative" marks a negative. The keywords "rot90", "rot180"
#  and "rot270" tell how far the picture was turned counter clockwise
#  in the viewer (none = not turned). The rotation is also written into
#  darktable's edit history in the sidecar (its "flip" module), so that
#  darktable shows the image turned. exiftool does the XMP
#  editing. It keeps the rest of an existing sidecar, e.g. darktable's
#  edit history, and handles unicode.
######################################################################

import hashlib
import json
import os
import re
import struct
import subprocess
import tempfile

NEGATIVE_TAG = 'negative'
ROTATION_TAGS = {1: 'rot90', 2: 'rot180', 3: 'rot270'}   # counter clockwise
# darktable's flip module takes an orientation number (a bit set: 1 = flip
# vertically, 2 = flip horizontally, 4 = swap x and y); found by exporting
# with each value. Key: counter clockwise quarter turns.
DARKTABLE_FLIP = {0: 0, 1: 6, 2: 3, 3: 5}
CREATOR = 'film-capture'      # xmp:CreatorTool of the sidecars that we create

TEMPLATE = '''<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/"
   xmp:CreatorTool="%s"/>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
''' % CREATOR


class MetaError(Exception):
    pass


def sidecar_path(path):
    return path + '.xmp'


def is_negative(tags):
    return NEGATIVE_TAG in [t.lower() for t in tags]


def rotation(tags):
    '''Number of 90 degree counter clockwise turns (0..3) that the tags say.'''
    lower = [t.lower() for t in tags]
    for k, name in ROTATION_TAGS.items():
        if name in lower:
            return k
    return 0


def with_rotation(tags, k):
    '''The tags with the rotation tag replaced by the one for k turns.'''
    names = set(ROTATION_TAGS.values())
    tags = [t for t in tags if t.lower() not in names]
    if k % 4:
        tags.append(ROTATION_TAGS[k % 4])
    return tags


def _is_ours(sidecar):
    '''True if we created this sidecar (and not e.g. darktable).'''
    try:
        with open(sidecar, encoding='utf-8', errors='replace') as f:
            return CREATOR in f.read(4000)
    except OSError:
        return False


def read(path):
    '''Return (tags, comment) of an image. ([], "") if it has no sidecar.'''
    sidecar = sidecar_path(path)
    if not os.path.exists(sidecar):
        return [], ''
    r = subprocess.run(['exiftool', '-j', '-charset', 'exiftool=utf8',
                        '-XMP-dc:Subject', '-XMP-dc:Description', sidecar],
                       capture_output=True, timeout=30)
    if r.returncode != 0:
        raise MetaError(r.stderr.decode('utf-8', 'replace').strip() or 'exiftool failed')
    d = json.loads(r.stdout.decode('utf-8'))[0]
    tags = d.get('Subject', [])
    if not isinstance(tags, list):
        tags = [tags]
    comment = d.get('Description', '')
    return [str(t) for t in tags], str(comment)


def write(path, tags, comment):
    '''Set the tags and the comment of an image, keeping anything else in
    its sidecar. Creates the sidecar if there is none.'''
    sidecar = sidecar_path(path)
    old_k = 0
    if not os.path.exists(sidecar):
        with open(sidecar, 'w', encoding='utf-8') as f:
            f.write(TEMPLATE)
    else:
        old_k = rotation(read(path)[0])
    with tempfile.TemporaryDirectory() as tmp:
        # Arguments go through files: that keeps unicode, newlines and
        # quotes intact. Repeating a list tag replaces the whole list.
        desc = os.path.join(tmp, 'description.txt')
        with open(desc, 'w', encoding='utf-8', newline='') as f:
            f.write(comment)
        lines = ['-charset', 'filename=utf8']
        lines += [f'-XMP-dc:Subject={t}' for t in tags] or ['-XMP-dc:Subject=']
        lines += [f'-XMP-dc:Description<={desc}' if comment else '-XMP-dc:Description=']
        args = os.path.join(tmp, 'args.txt')
        with open(args, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        r = subprocess.run(['exiftool', '-overwrite_original', '-charset',
                            'exiftool=utf8', '-@', args, sidecar],
                           capture_output=True, timeout=30)
    out = (r.stdout + r.stderr).decode('utf-8', 'replace')
    if r.returncode != 0 or 'updated' not in out:
        raise MetaError(out.strip() or 'exiftool failed')
    set_darktable_rotation(sidecar, rotation(tags), old_k)


# -- darktable ----------------------------------------------------------
#  darktable's sidecars come in two XML styles: darktable writes the
#  properties as attributes (<rdf:Description darktable:history_end="1" ...>,
#  <rdf:li darktable:operation="flip" .../>), exiftool as elements. Both
#  are read and kept as they are.
_NS_RE = re.compile(r'xmlns:([A-Za-z_][\w.-]*)=["\']([^"\']+)["\']')
_RDF = '{http://www.w3.org/1999/02/22-rdf-syntax-ns#}'
_DT = '{http://darktable.sf.net/}'
_BLENDOP = 'gz10eJxjYIAACQYYOOHEgAZY0QUYGBgYsYgxMDTYQ/BI5VMX/P///z+IAQBqch0F'


def _flip_hex(k):
    return struct.pack('<i', DARKTABLE_FLIP[k % 4]).hex()


def _get(node, name):
    '''A darktable property of a node: an attribute or a child element.'''
    if _DT + name in node.attrib:
        return node.attrib[_DT + name]
    child = node.find(_DT + name)
    return None if child is None else (child.text or '')


def _put(node, name, value):
    '''Set a darktable property, in the style the node already uses
    (attribute, else child element).'''
    if _DT + name in node.attrib:
        node.attrib[_DT + name] = str(value)
        return
    child = node.find(_DT + name)
    if child is None:
        import xml.etree.ElementTree as ET
        child = ET.SubElement(node, _DT + name)
    child.text = str(value)


def _new_entry(ET, num, operation, modversion, params):
    '''A history item (an edit of one darktable module).'''
    li = ET.Element(_RDF + 'li', {_RDF + 'parseType': 'Resource'})
    for name, value in (('blendop_params', _BLENDOP), ('blendop_version', 14),
                        ('enabled', 1), ('modversion', modversion), ('multi_name', ''),
                        ('multi_name_hand_edited', 0), ('multi_priority', 0),
                        ('num', num), ('operation', operation),
                        ('params', params)):
        ET.SubElement(li, _DT + name).text = str(value)
    return li


def _new_flip(ET, num, k):
    return _new_entry(ET, num, 'flip', 2, _flip_hex(k))


def set_darktable_rotation(sidecar, k, old_k=0):
    '''Make darktable's flip module in the sidecar turn the image k quarter
    turns counter clockwise. Without a rotation (k = 0) the flip is only
    reset if there was one before (old_k), i.e. one that we put there, so
    that darktable's own automatic flip ("from EXIF") and a rotation that
    the user did in darktable are left alone.'''
    k %= 4
    if k == 0 and old_k % 4 == 0:
        return
    import xml.etree.ElementTree as ET
    with open(sidecar, encoding='utf-8') as f:
        text = f.read()
    for prefix, uri in _NS_RE.findall(text):
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass
    ET.register_namespace('darktable', _DT[1:-1])
    try:
        root = ET.fromstring(text.encode('utf-8'))
    except ET.ParseError as e:
        raise MetaError(f'Cannot read {sidecar} to set the darktable rotation: {e}')
    if not _apply_rotation(ET, root, k):
        return
    ET.indent(root, space=' ')
    body = ET.tostring(root, encoding='unicode')
    head = re.match(r'\s*(<\?xml[^>]*\?>)?\s*(<\?xpacket[^>]*\?>)?', text)
    tail = re.search(r'(<\?xpacket end[^>]*\?>)\s*$', text)
    out = (head.group(1) or '<?xml version="1.0" encoding="UTF-8"?>') + '\n'
    out += (head.group(2) + '\n' if head.group(2) else '') + body + '\n'
    out += (tail.group(1) + '\n' if tail else '')
    tmp = sidecar + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(out)
    os.replace(tmp, sidecar)


def _apply_rotation(ET, root, k):
    '''Edit the parsed sidecar. Returns False if nothing had to change.'''
    target = _flip_hex(k)
    rdf = root.find(_RDF + 'RDF')
    if rdf is None:
        return False
    descriptions = rdf.findall(_RDF + 'Description')
    holder = next((d for d in descriptions if d.find(_DT + 'history') is not None), None)
    if holder is None:
        if k == 0:
            return False
        holder = ET.SubElement(rdf, _RDF + 'Description', {_RDF + 'about': ''})
        for name, value in (('auto_presets_applied', 0), ('history_end', 0),
                            ('iop_order_version', 4), ('raw_params', 0),
                            ('xmp_version', 5)):
            if all(_get(d, name) is None for d in descriptions):
                ET.SubElement(holder, _DT + name).text = str(value)
        history = ET.SubElement(holder, _DT + 'history')
    else:
        history = holder.find(_DT + 'history')
    seq = history.find(_RDF + 'Seq')
    if seq is None:
        seq = ET.SubElement(history, _RDF + 'Seq')
    items = seq.findall(_RDF + 'li')
    flips = [li for li in items if _get(li, 'operation') == 'flip']
    changed = False
    if flips:
        li = flips[-1]
        num = int(_get(li, 'num') or 0)
        if _get(li, 'params') != target:
            _put(li, 'params', target)
            _put(li, 'enabled', 1)
            changed = True
    else:
        if k == 0:
            return False
        nums = [int(_get(li, 'num') or 0) for li in items]
        num = max(nums) + 1 if nums else 0
        seq.append(_new_flip(ET, num, k))
        changed = True
    if k:
        changed |= _mark_altered(rdf, holder, target)
    if not changed:
        return False
    # The history is applied up to history_end
    for d in rdf.findall(_RDF + 'Description'):
        end = _get(d, 'history_end')
        if end is not None:
            if int(end or 0) < num + 1:
                _put(d, 'history_end', num + 1)
            return True
    _put(holder, 'history_end', num + 1)
    return True


def _mark_altered(rdf, holder, params):
    '''darktable takes an imported history for the automatic "basic" one
    when its current hash equals the basic hash (or there is none), and then
    still shows the embedded JPEG as the thumbnail, i.e. not rotated.
    Different hashes make it an edited image. (Any values do; darktable
    computes its own when the image is edited.) Returns True if changed.'''
    where = {}
    for name in ('history_basic_hash', 'history_current_hash'):
        for d in rdf.findall(_RDF + 'Description'):
            if _get(d, name) is not None:
                where[name] = d
                break
        else:
            where[name] = holder
    basic = _get(where['history_basic_hash'], 'history_basic_hash')
    current = _get(where['history_current_hash'], 'history_current_hash')
    if basic and current and basic != current:
        return False
    _put(where['history_basic_hash'], 'history_basic_hash',
         hashlib.md5(b'').hexdigest())
    _put(where['history_current_hash'], 'history_current_hash',
         hashlib.md5(b'film-capture flip ' + params.encode()).hexdigest())
    return True


def _parse(text):
    import xml.etree.ElementTree as ET
    for prefix, uri in _NS_RE.findall(text):
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass
    ET.register_namespace('darktable', _DT[1:-1])
    try:
        return ET, ET.fromstring(text.encode('utf-8'))
    except ET.ParseError as e:
        raise MetaError(f'Cannot read the sidecar: {e}')


def _history_items(root):
    '''The history items (as darktable's properties dicts) in order.'''
    rdf = root.find(_RDF + 'RDF')
    items = []
    for d in (rdf.findall(_RDF + 'Description') if rdf is not None else []):
        hist = d.find(_DT + 'history')
        if hist is not None and hist.find(_RDF + 'Seq') is not None:
            for li in hist.find(_RDF + 'Seq').findall(_RDF + 'li'):
                items.append({n: _get(li, n) for n in ('num', 'operation', 'params', 'enabled')})
    return items


def history_modules(text):
    '''The names of the modules that have an edit in a sidecar's history.'''
    try:
        _, root = _parse(text)
    except MetaError:
        return set()
    return {i['operation'] for i in _history_items(root)}


def history_signature(text, with_flip=False):
    '''A short hash of the edits in a sidecar, not counting the rotation
    (the flip module, unless with_flip), nor the tags: what decides the
    developed picture.'''
    try:
        _, root = _parse(text)
    except MetaError:
        return ''
    h = hashlib.sha1()
    for i in _history_items(root):
        if with_flip or i['operation'] != 'flip':
            h.update(repr((i['num'], i['operation'], i['params'], i['enabled'])).encode())
    return h.hexdigest()


def development_sidecar(text, modules, flip=None):
    '''The text of a sidecar to develop an image with: the given one (None:
    an empty one) with the modules (operation, modversion, params) that it
    has no edit of added, and, unless flip is None, the rotation set to flip
    quarter turns. Used for a temporary copy: the real sidecar is not
    changed.'''
    ET, root = _parse(text or TEMPLATE)
    rdf = root.find(_RDF + 'RDF')
    descriptions = rdf.findall(_RDF + 'Description')
    holder = next((d for d in descriptions if d.find(_DT + 'history') is not None), None)
    if holder is None:
        holder = ET.SubElement(rdf, _RDF + 'Description', {_RDF + 'about': ''})
        for name, value in (('auto_presets_applied', 0), ('history_end', 0),
                            ('iop_order_version', 4), ('raw_params', 0),
                            ('xmp_version', 5)):
            if all(_get(d, name) is None for d in descriptions):
                ET.SubElement(holder, _DT + name).text = str(value)
        ET.SubElement(holder, _DT + 'history')
    history = holder.find(_DT + 'history')
    seq = history.find(_RDF + 'Seq')
    if seq is None:
        seq = ET.SubElement(history, _RDF + 'Seq')
    present = {_get(li, 'operation') for li in seq.findall(_RDF + 'li')}
    num = max([int(_get(li, 'num') or 0) for li in seq.findall(_RDF + 'li')] + [-1]) + 1
    for operation, modversion, params in modules:
        if operation not in present:
            seq.append(_new_entry(ET, num, operation, modversion, params))
            num += 1
    if flip is not None:
        _apply_rotation(ET, root, flip % 4)
    end_holder = next((d for d in rdf.findall(_RDF + 'Description')
                       if _get(d, 'history_end') is not None), holder)
    _put(end_holder, 'history_end', num)
    return ET.tostring(root, encoding='unicode')


def sync_directory(directory):
    '''Write the rotation tags of all the captures in a directory into the
    darktable edit history of their sidecars (for captures made before that
    was done, and sidecars that darktable rewrote). Returns how many
    sidecars were changed.'''
    changed = 0
    for name in os.listdir(directory):
        if not name.lower().endswith('.xmp'):
            continue
        sidecar = os.path.join(directory, name)
        try:
            with open(sidecar, encoding='utf-8') as f:
                text = f.read()
            tags = re.findall(r'<rdf:li>([^<]*)</rdf:li>', text)
            k = rotation(tags)
            if k:
                before = text
                set_darktable_rotation(sidecar, k, k)
                with open(sidecar, encoding='utf-8') as f:
                    changed += f.read() != before
        except (OSError, MetaError, UnicodeDecodeError):
            continue
    return changed


def record_capture(path, negative, orientation=0):
    '''Called for a new capture: remember that it is a negative, and how it
    was rotated.

    A sidecar that we made for an earlier picture with the same file name
    is stale, and is removed. One that is not ours (darktable's) is kept,
    and only gets the tag. Nothing is written for an unrotated positive.'''
    sidecar = sidecar_path(path)
    if os.path.exists(sidecar) and _is_ours(sidecar):
        os.remove(sidecar)
    if negative or orientation % 4:
        tags, comment = read(path)
        new = with_rotation(tags, orientation)
        if negative and not is_negative(new):
            new.append(NEGATIVE_TAG)
        if new != tags:
            write(path, new, comment)
