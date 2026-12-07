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
#  in the viewer (none = not turned). exiftool does the XMP
#  editing. It keeps the rest of an existing sidecar, e.g. darktable's
#  edit history, and handles unicode.
######################################################################

import json
import os
import subprocess
import tempfile

NEGATIVE_TAG = 'negative'
ROTATION_TAGS = {1: 'rot90', 2: 'rot180', 3: 'rot270'}   # counter clockwise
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
    if not os.path.exists(sidecar):
        with open(sidecar, 'w', encoding='utf-8') as f:
            f.write(TEMPLATE)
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
