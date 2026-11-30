"""Render saved DXF geometry; never infer, repair or reclassify objects."""
import io
import os
from pathlib import Path

from shapely.geometry import shape
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

VERSION = 'dxf-review-2'
COLORS = {'wall': '#252525', 'column': '#252525', 'fixed': '#252525',
          'glass': '#2455CB', 'virtual': '#E39113', 'open_boundary': '#E39113',
          'chair': '#278326', 'sofa': '#008B87', 'seating': '#C04437',
          'table': '#909090', 'cabinet': '#9F35AA', 'boundary': '#C04437',
          'unknown': '#C04437'}
LABELS = {'wall': '实体墙 / 柱', 'column': '实体墙 / 柱', 'fixed': '固定构件',
          'glass': '玻璃', 'virtual': '虚线边界', 'open_boundary': '开放边界',
          'chair': '椅子', 'sofa': '沙发', 'seating': '待分类座具',
          'table': '桌', 'cabinet': '柜', 'boundary': '待确认边界', 'unknown': '待分类对象'}


def chinese_font():
    from matplotlib.font_manager import FontProperties, findfont
    configured = os.environ.get('CJK_FONT_PATH')
    if configured:
        if not Path(configured).is_file():
            raise ValueError('CJK_FONT_PATH does not point to a font file.')
        return FontProperties(fname=configured)
    for name in ('Heiti TC', 'Heiti SC', 'PingFang SC', 'Microsoft YaHei',
                 'Noto Sans CJK SC', 'WenQuanYi Micro Hei', 'SimHei'):
        try:
            return FontProperties(fname=findfont(name, fallback_to_default=False))
        except ValueError:
            pass
    raise ValueError('DXF review needs a Chinese font; set CJK_FONT_PATH to a local TTF/OTF/TTC.')


def scene(result):
    """Use reviewed object roles over their original mixed seating layer."""
    groups = {h: o for o in result.get('furniture_objects', []) for h in o['handles']}
    strokes, labels, grouped = [], [], {}
    for entity in result['entities']:
        obj = groups.get(entity['handle'])
        parts = []
        for part in entity['parts']:
            role = obj['role'] if obj else part['role']
            if role == 'ignore':
                continue
            g = shape(part['geometry'])
            if g.is_empty:
                continue
            strokes.append((g, role))
            parts.append(g)
        if not parts:
            continue
        if obj and len(obj['handles']) > 1:
            grouped[obj['id']] = obj
        else:
            g = unary_union(parts)
            p = g.representative_point() if g.geom_type == 'Polygon' else g.centroid
            labels.append((entity['handle'], p, role))
    links = []
    for index, obj in enumerate(grouped.values(), 1):
        tag = f'G{index:02d}'
        geometries = [g for e in result['entities'] if e['handle'] in obj['handles']
                      for g in [unary_union([shape(p['geometry']) for p in e['parts']])]
                      if not g.is_empty]
        footprint = shape(obj['footprint']) if obj.get('footprint') else unary_union(geometries)
        if not footprint.is_empty:
            labels.append((tag, footprint.representative_point(), obj['role']))
        links.append(tag + ' = ' + ' + '.join(obj['handles']))
    selected = result.get('net_polygon') if result.get('features', {}).get('net_area_m2') is not None else None
    return strokes, labels, links, selected


def render(result):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch, PathPatch
    from matplotlib.path import Path as MPath
    font = chinese_font()
    strokes, labels, links, selected = scene(result)
    bounds = unary_union([g for g, _ in strokes]).bounds if strokes else (0, 0, 1, 1)
    dx, dy = max(bounds[2]-bounds[0], .1), max(bounds[3]-bounds[1], .1)
    width = 13
    height = min(20, max(9, 11 * dy / dx + 2.3 + len(links)*.2))
    figure = Figure(figsize=(width, height))
    FigureCanvasAgg(figure)
    footer = 1.05 + .17 * len(links)
    ax = figure.add_axes([.075, footer/height, .89, 1-(footer+1.1)/height])

    def draw(g, **kwargs):
        if g.is_empty:
            return
        if g.geom_type == 'Polygon':
            draw(g.boundary, **kwargs)
        elif g.geom_type in ('LineString', 'LinearRing'):
            ax.plot(*g.xy, **kwargs)
        else:
            for p in getattr(g, 'geoms', []):
                draw(p, **kwargs)

    def fill(g):
        if g.geom_type == 'Polygon':
            g = orient(g, sign=1)
            vertices, codes = [], []
            for ring in [g.exterior, *g.interiors]:
                coords = list(ring.coords)
                vertices.extend(coords)
                codes.extend([MPath.MOVETO] + [MPath.LINETO]*(len(coords)-2) + [MPath.CLOSEPOLY])
            ax.add_patch(PathPatch(MPath(vertices, codes), facecolor='#D9F4F4', edgecolor='none', zorder=0))
        else:
            for p in getattr(g, 'geoms', []):
                fill(p)

    if selected:
        fill(shape(selected))
    used = set()
    for g, role in strokes:
        used.add(role)
        draw(g, color=COLORS.get(role, COLORS['unknown']),
             linewidth=.95 if role in ('wall', 'column', 'fixed') else .7,
             linestyle='--' if role in ('virtual', 'open_boundary') else '-', zorder=2)
    unknown = result.get('enclosure', {}).get('unknown_boundary')
    if unknown and not shape(unknown).is_empty:
        draw(shape(unknown), color=COLORS['boundary'], linewidth=1.6, linestyle=':', zorder=3)
        used.add('boundary')
    ax.set_xlim(bounds[0]-.05*dx, bounds[2]+.05*dx)
    ax.set_ylim(bounds[1]-.05*dy, bounds[3]+.05*dy)
    ax.set_aspect('equal', adjustable='box')
    ax.set_axisbelow(True)
    ax.grid(color='#E6E6E6', linewidth=.6, alpha=.8)
    unit = 'm' if result['_meta']['geometry_coordinate_unit'] == 'm' else '图纸单位（未换算）'
    ax.set_xlabel('X / '+unit, fontproperties=font, fontsize=10)
    ax.set_ylabel('Y / '+unit, fontproperties=font, fontsize=10)
    ax.tick_params(labelsize=9)
    source = Path(result['_meta'].get('source_dxf', 'unit.dxf'))
    title = source.parent.name or source.stem
    figure.text(.075, 1-.35/height, title+' · DXF对象复核', fontproperties=font, fontsize=17)
    state = '浅青色：已确认净区' if selected else '净区待确认：不填色'
    figure.text(.075, 1-.70/height, state+'   |   编号对应DXF图元；G编号表示组合对象',
                fontproperties=font, fontsize=10, color='#555555')
    # Small local offsets prevent dense handles from obscuring each other.
    figure.canvas.draw()
    renderer = figure.canvas.get_renderer()
    occupied = []
    for text, point, role in labels:
        annotation = None
        for ox, oy in [(0,0),(0,9),(0,-9),(12,0),(-12,0),(0,18),(0,-18),(20,9),(-20,-9)]:
            annotation = ax.annotate(text, (point.x,point.y), xytext=(ox,oy), textcoords='offset points',
                ha='center', va='center', fontsize=7.2, color=COLORS.get(role, '#C04437'),
                bbox={'facecolor':'white','alpha':.6,'edgecolor':'none','pad':.15}, zorder=4)
            box = annotation.get_window_extent(renderer).expanded(1.06,1.15)
            if not any(box.overlaps(b) for b in occupied):
                break
            annotation.remove()
            annotation = None
        if annotation is None:
            annotation = ax.annotate(text,(point.x,point.y),xytext=(25,18),textcoords='offset points',
                ha='center',va='center',fontsize=7.2,color=COLORS.get(role,'#C04437'),zorder=4)
            box = annotation.get_window_extent(renderer)
            ox,oy=25,18
        if ox or oy:
            ax.annotate('',(point.x,point.y),xytext=(ox,oy),textcoords='offset points',
                        arrowprops={'arrowstyle':'-','color':COLORS.get(role,'#999999'),'lw':.35},zorder=3)
        occupied.append(box)
    handles, seen = [], set()
    for role in COLORS:
        if role in used and LABELS[role] not in seen:
            seen.add(LABELS[role])
            handles.append(Line2D([0],[0],color=COLORS[role],lw=1.2,
                linestyle='--' if role in ('virtual','open_boundary') else '-',label=LABELS[role]))
    if selected:
        handles.append(Patch(facecolor='#D9F4F4',label='已确认净区'))
    legend_font = font.copy(); legend_font.set_size(9)
    figure.legend(handles=handles,loc='upper center',bbox_to_anchor=(.52,(footer-.35)/height),
                  ncol=5,frameon=False,prop=legend_font)
    for i,line in enumerate(links):
        figure.text(.08,(.17*(len(links)-i)+.12)/height,line,fontsize=8,color='#555555')
    data = io.BytesIO()
    figure.savefig(data,format='png',dpi=160,facecolor='white')
    figure.clear()
    return data.getvalue()
