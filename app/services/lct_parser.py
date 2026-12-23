import re
from dataclasses import dataclass, field as datafield


@dataclass
class FieldDef:
    field_type: str   # KEY, BASE, TRANS, CTX
    name: str
    datatype: str
    ref_entity: str = None  # set when datatype == 'REFERENCES'


@dataclass
class EntityDef:
    name: str
    fields: list = datafield(default_factory=list)
    children: list = datafield(default_factory=list)

    @property
    def key_fields(self):
        return [f for f in self.fields if f.field_type == 'KEY']

    @property
    def non_key_fields(self):
        return [f for f in self.fields if f.field_type != 'KEY']


class LctParser:
    """Parses Oracle FNDLOAD .lct configuration files."""

    def parse_file(self, path: str, primary_entity: str = None) -> dict:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
        filename = re.split(r'[/\\]', path)[-1]
        return self.parse(content, filename=filename, primary_entity=primary_entity)

    def parse(self, content: str, filename: str = '', primary_entity: str = None) -> dict:
        """
        primary_entity=None  -> modo clásico: la primaria es la última raíz en orden de
                                DOWNLOAD y el bloque DEFINE incluye todas las entidades.
        primary_entity='X'   -> LCTs multi-objeto (ej. afscursp.lct: usuarios, responsabilidades,
                                aplicaciones...). El bloque DEFINE incluye solo 'X' y las entidades
                                alcanzables por REFERENCES, como hace FNDLOAD.
        """
        entities, root_entities = self._parse_defines(content)
        downloads = self._parse_downloads(content)
        explicit_primary = primary_entity is not None
        if explicit_primary and primary_entity not in entities:
            raise ValueError(f"Entidad primaria '{primary_entity}' no existe en {filename}")
        if not explicit_primary:
            # Primary entity = last root entity in DOWNLOAD order (FNDLOAD downloads
            # dependencies before the main entity, so the main entity is always last).
            root_names_set = {e.name for e in root_entities}
            for name in downloads:
                if name in root_names_set:
                    primary_entity = name
        return {
            'ldrconfig': self._extract_ldrconfig(content, filename),
            'dbdrv': self._extract_dbdrv(content),
            'entities': entities,
            'root_entities': root_entities,
            'downloads': downloads,
            'primary_entity': primary_entity,
            'define_block': self._extract_define_block_text(
                content, entities, primary_entity, downloads,
                only_reachable=explicit_primary),
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _extract_ldrconfig(self, content: str, filename: str) -> str:
        m = re.search(r'\$Header:\s+(\S+\.lct\s+[\d.]+)', content)
        return m.group(1) if m else filename

    @staticmethod
    def _extract_dbdrv(content: str) -> str:
        """Texto de `COMMENT = "dbdrv: ..."` (FNDLOAD lo vuelca como `# dbdrv: ...`)."""
        m = re.search(r'^COMMENT\s*=\s*"(dbdrv:[^"]*)"', content, re.MULTILINE)
        return m.group(1) if m else ''

    def _parse_defines(self, content: str):
        """Return (entities_dict, root_entities_list)."""
        entities = {}
        root_entities = []
        stack = []

        for line in content.split('\n'):
            s = line.strip()
            if not s or s.startswith('#') or s.startswith('COMMENT'):
                continue
            if re.match(r'^(DOWNLOAD|UPLOAD|PREPARE)\b', s):
                break

            m = re.match(r'^DEFINE\s+(\w+)', s)
            if m:
                ent = EntityDef(name=m.group(1))
                if stack:
                    stack[-1].children.append(ent)
                else:
                    root_entities.append(ent)
                entities[ent.name] = ent
                stack.append(ent)
                continue

            m = re.match(r'^END\s+\w+', s)
            if m and stack:
                stack.pop()
                continue

            m = re.match(r'^(KEY|BASE|TRANS|CTX)\s+(\w+)\s+(.*)', s)
            if m and stack:
                rest = m.group(3).strip()
                dtype = rest.split()[0] if rest else ''
                ref_m = re.match(r'REFERENCES\s+(\w+)', rest)
                ref_entity = ref_m.group(1) if ref_m else None
                stack[-1].fields.append(FieldDef(m.group(1), m.group(2), dtype, ref_entity))

        return entities, root_entities

    def _parse_downloads(self, content: str) -> dict:
        """Return dict {entity_name: sql_string}."""
        downloads = {}
        pattern = re.compile(r'DOWNLOAD\s+(\w+)\s*\n\s*"(.*?)"', re.DOTALL)
        for m in pattern.finditer(content):
            downloads[m.group(1)] = m.group(2).strip()
        return downloads

    def _reorder_block_children(self, lines: list, dl_order: list,
                                by_definition: bool = False) -> list:
        """
        Reorder immediate nested DEFINE sub-blocks within a DEFINE block's lines
        so they appear in REVERSE DOWNLOAD order (later-downloaded child first).
        Applies recursively to each nested block's own children.
        by_definition (modo primaria): FNDLOAD escribe los hijos en orden inverso al del
        DEFINE del LCT (coincide con el orden de DOWNLOAD salvo en afscprof.lct).
        """
        if not lines:
            return lines

        # lines[0] = "DEFINE NAME ...", lines[-1] = "END NAME"
        header = [lines[0]]
        footer = [lines[-1]] if len(lines) > 1 else []
        body = lines[1:len(lines) - 1] if len(lines) > 2 else []

        # Scan body for nested DEFINE blocks at depth 0 within this block
        field_lines = []    # field definitions before/between nested DEFINEs
        nested = []         # list of (name, [lines]) for each nested DEFINE
        depth = 0
        cur_name = None
        cur_block = []

        for line in body:
            s = line.strip()
            if depth == 0:
                m = re.match(r'^DEFINE\s+(\w+)', s)
                if m:
                    cur_name = m.group(1)
                    cur_block = [line]
                    depth = 1
                else:
                    field_lines.append(line)
            else:
                cur_block.append(line)
                if re.match(r'^DEFINE\b', s):
                    depth += 1
                elif re.match(r'^END\b', s):
                    depth -= 1
                    if depth == 0:
                        # Recurse into this nested block before storing
                        reordered = self._reorder_block_children(cur_block, dl_order,
                                                                 by_definition)
                        nested.append((cur_name, reordered))
                        cur_name = None
                        cur_block = []

        if not nested:
            return lines

        # Sort nested blocks: later in DOWNLOAD → earlier in DEFINE output
        def _dl_pos(name):
            try:
                return dl_order.index(name)
            except ValueError:
                return len(dl_order)

        if by_definition:
            nested_sorted = list(reversed(nested))
        else:
            nested_sorted = sorted(nested, key=lambda x: _dl_pos(x[0]), reverse=True)

        # Reassemble: field lines first, then sorted nested blocks (blank line between)
        new_body = list(field_lines)
        for i, (_, blk) in enumerate(nested_sorted):
            if i > 0:
                new_body.append('')
            new_body.extend(blk)

        return header + new_body + footer

    def _extract_define_block_text(self, content: str,
                                    entities: dict = None,
                                    primary_entity: str = None,
                                    downloads: dict = None,
                                    only_reachable: bool = False) -> str:
        """
        Extract top-level DEFINE blocks and reorder them to match FNDLOAD output
        (con only_reachable=True se omiten las entidades no alcanzables desde la primaria):
        primary entity first, then referenced entities in DFS order (following
        REFERENCES fields recursively through children), then any remaining entities.
        Nested children within each block are reordered in reverse DOWNLOAD order.
        """
        # Collect lines up to the first DOWNLOAD/UPLOAD/PREPARE, skipping comments
        raw_lines = []
        depth = 0
        for line in content.split('\n'):
            s = line.strip()
            if s.startswith('#') or s.startswith('COMMENT'):
                continue
            if re.match(r'^(DOWNLOAD|UPLOAD|PREPARE)\b', s):
                break
            if re.match(r'^DEFINE\b', s):
                depth += 1
            if depth > 0:
                raw_lines.append(line.rstrip())
            if re.match(r'^END\b', s) and depth > 0:
                depth -= 1
        while raw_lines and not raw_lines[0].strip():
            raw_lines.pop(0)

        if not entities or not primary_entity:
            return '\n'.join(raw_lines)

        # Split raw_lines into top-level DEFINE blocks: name → [lines]
        top_blocks = {}   # preserves individual block lines
        lct_order = []    # LCT file order of top-level entities (fallback)
        cur_name = None
        cur_block = []
        blk_depth = 0
        for line in raw_lines:
            s = line.strip()
            m = re.match(r'^DEFINE\s+(\w+)', s)
            if m and blk_depth == 0:
                cur_name = m.group(1)
                blk_depth = 1
                cur_block = [line]
                lct_order.append(cur_name)
            elif blk_depth > 0:
                cur_block.append(line)
                if re.match(r'^DEFINE\b', s):
                    blk_depth += 1
                elif re.match(r'^END\b', s):
                    blk_depth -= 1
                    if blk_depth == 0:
                        top_blocks[cur_name] = cur_block
                        cur_name = None
                        cur_block = []

        # Reorder nested children within each top-level block (reverse DOWNLOAD order)
        dl_order = list(downloads.keys()) if downloads else []
        if dl_order:
            top_blocks = {
                name: self._reorder_block_children(blk, dl_order, only_reachable)
                for name, blk in top_blocks.items()
            }

        # DFS from primary_entity following REFERENCES fields.
        # Traverses the entity's own fields AND all children recursively.
        visited = []

        def _follow(ent):
            # En modo primaria (afsload.lct) FNDLOAD recorre los REFERENCES del DEFINE
            # en orden inverso (FUNCTION: OBJECT antes que FORM); el modo clásico no cambia.
            for fdef in (reversed(ent.fields) if only_reachable else ent.fields):
                if fdef.datatype == 'REFERENCES' and fdef.ref_entity:
                    ref = fdef.ref_entity
                    if ref not in visited and ref in top_blocks:
                        visited.append(ref)
                        if ref in entities:
                            _follow(entities[ref])
            for child in ent.children:
                _follow(child)

        if primary_entity in top_blocks:
            visited.append(primary_entity)
            if primary_entity in entities:
                _follow(entities[primary_entity])

        # Append any top-level entities not yet reached, in LCT file order
        # (omitido en modo only_reachable: FNDLOAD solo emite las entidades relacionadas)
        if not only_reachable:
            for name in lct_order:
                if name not in visited and name in top_blocks:
                    visited.append(name)

        # Reassemble
        parts = ['\n'.join(top_blocks[n]) for n in visited if n in top_blocks]
        text = '\n\n'.join(parts)
        return self._normalize_define_text(text, entities) if only_reachable else text

    @staticmethod
    def _normalize_define_text(text: str, entities: dict) -> str:
        """
        Deja el bloque DEFINE con el formato que escribe FNDLOAD:
          - sangría por nivel de anidamiento (2 espacios), sin tabs
          - columnas alineadas: tipo (6) + nombre (32) + definición
          - sin la cláusula "AS <alias>" de REFERENCES
          - KEY ... REFERENCES X se expande al tipo de la KEY de X (ej. VARCHAR2(50))
        """
        # FNDLOAD indenta cada DEFINE hijo 2 espacios más que su padre y, además,
        # 2 espacios extra por cada hermano que ya imprimió (de ahí la escalera de
        # ALR_ALERTS). Con un solo hijo coincide con la sangría simple por nivel.
        out = []
        stack = []  # [indent_del_DEFINE, hijos_ya_impresos]
        for raw in text.split('\n'):
            s = raw.strip()
            if not s:
                # el LCT deja blancos donde había comentarios: FNDLOAD no repite blancos
                if out and out[-1] != '':
                    out.append('')
                continue
            m = re.match(r'^DEFINE\s+(\w+)', s)
            if m:
                if stack:
                    indent = stack[-1][0] + 2 + 2 * stack[-1][1]
                    stack[-1][1] += 1
                else:
                    indent = 0
                stack.append([indent, 0])
                out.append(' ' * indent + f'DEFINE {m.group(1)}')
                continue
            m = re.match(r'^END\s+(\w+)', s)
            if m:
                if out and out[-1] == '':
                    out.pop()      # FNDLOAD no deja blancos antes de un END
                indent = stack.pop()[0] if stack else 0
                out.append(' ' * indent + f'END {m.group(1)}')
                continue
            depth = (stack[-1][0] + 2) // 2 if stack else 0  # sangría de los campos
            m = re.match(r'^(KEY|BASE|TRANS|CTX)\s+(\w+)\s+(.*)$', s)
            if m:
                kind, name, rest = m.group(1), m.group(2), m.group(3).strip()
                # KEY X REFERENCES E AS a, b: una KEY por alias, con el tipo de cada KEY de E
                multi = re.match(r'REFERENCES\s+(\w+)\s+AS\s+(\w+(?:\s*,\s*\w+)+)\s*$', rest)
                if kind == 'KEY' and multi and multi.group(1) in entities:
                    aliases = [a.strip() for a in multi.group(2).split(',')]
                    keys = entities[multi.group(1)].key_fields
                    if len(keys) == len(aliases):
                        for a, kf in zip(aliases, keys):
                            out.append('  ' * depth + f'{kind:<6}{a:<32}{kf.datatype}'.rstrip())
                        continue
                rest = re.sub(r'\s+AS\s+\w+\s*$', '', rest)
                ref = re.match(r'REFERENCES\s+(\w+)$', rest)
                if kind == 'KEY' and ref and ref.group(1) in entities:
                    keys = entities[ref.group(1)].key_fields
                    if len(keys) == 1:
                        rest = keys[0].datatype
                if rest == 'NUMBER':
                    rest = 'NUMBER(22)'     # FNDLOAD escribe la precision por defecto
                out.append('  ' * depth + f'{kind:<6}{name:<32}{rest}'.rstrip())
                continue
            out.append('  ' * depth + s)
        return '\n'.join(out)
