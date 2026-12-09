"""Membuat workbook LDA terpisah; workbook pengguna tidak ditimpa."""
import copy
import csv
import json
from pathlib import Path
from uuid import uuid4
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data/processed'
SOURCES = {
    'news': 'nusantaratv_lda_news.csv',
    'topics': 'nusantaratv_topics.csv',
    'keywords': 'nusantaratv_topic_keywords.csv',
    'distribution': 'nusantaratv_document_topics.csv',
    'evaluation': 'nusantaratv_model_evaluations.csv',
}
FILTER_FIELDS = ['publication_date', 'author', 'topic_name', 'title', 'is_noun']
INTEGERS = {'article_count','topic_index','distribution_topic_index','year','quarter','published_hour',
            'word_count','cleaned_word_count','word_rank','n_topics','occupied_topics'}
REALS = {'probability','dominant_topic_probability','word_probability','article_share','coherence_cv',
         'perplexity','topic_diversity','selection_score'}


# Jenis data eksplisit menjaga ID dan versi model sebagai string.
def column_type(name):
    if name in INTEGERS:
        return 'integer'
    if name in REALS:
        return 'real'
    if name == 'publication_date':
        return 'date'
    return 'string'


# Dimensi numerik tidak berubah menjadi measure saat dipakai dalam worksheet.
def is_measure(field):
    return column_type(field) in {'integer', 'real'} and field not in {
        'topic_index', 'distribution_topic_index', 'year', 'quarter',
        'published_hour', 'word_rank', 'n_topics'}


# Sumber data federated mengikuti struktur workbook yang sudah dipakai proyek.
def datasource(parent, key, filename):
    with (DATA / filename).open(encoding='utf-8', newline='') as stream:
        fields = next(csv.reader(stream))
    name, connection_name = 'federated.lda_' + key, 'textscan.lda_' + key
    source = ET.SubElement(parent,'datasource',caption='LDA '+key,inline='true',name=name,version='18.1')
    connection = ET.SubElement(source,'connection',{'class':'federated'})
    named = ET.SubElement(ET.SubElement(connection,'named-connections'),'named-connection',caption=filename,name=connection_name)
    ET.SubElement(named,'connection',{'class':'textscan','directory':str(DATA.resolve()).replace('\\','/'),
                                   'filename':filename,'password':'','server':''})
    relation = ET.SubElement(connection,'relation',connection=connection_name,name=filename,
                             table='['+filename.replace('.csv','#csv')+']',type='table')
    columns = ET.SubElement(relation,'columns',{'character-set':'UTF-8','header':'yes','locale':'en_US','separator':','})
    records = ET.SubElement(connection,'metadata-records')
    object_id = filename + '_LDA'
    ET.SubElement(source,'aliases',enabled='yes')
    for ordinal, field in enumerate(fields):
        dtype = column_type(field)
        measure = is_measure(field)
        ET.SubElement(columns,'column',datatype=dtype,name=field,ordinal=str(ordinal))
        record = ET.SubElement(records,'metadata-record',{'class':'column'})
        for tag, text in {'remote-name':field,'remote-type':{'integer':'20','real':'5','date':'7','string':'129'}[dtype],
                          'local-name':'['+field+']','parent-name':'['+filename+']','remote-alias':field,
                          'ordinal':str(ordinal),'local-type':dtype,'aggregation':'Sum' if measure else 'Count',
                          'contains-null':'true','object-id':'['+object_id+']'}.items():
            ET.SubElement(record,tag).text=text
        ET.SubElement(source,'column',caption=field.replace('_',' ').title(),datatype=dtype,name='['+field+']',
                      role='measure' if measure else 'dimension',type='quantitative' if measure else 'ordinal' if dtype=='date' else 'nominal')
    ET.SubElement(source,'column',caption=filename,datatype='table',
                  name='[__tableau_internal_object_id__].['+object_id+']',role='measure',type='quantitative')
    graph=ET.SubElement(source,'object-graph')
    obj=ET.SubElement(ET.SubElement(graph,'objects'),'object',caption=filename,id=object_id)
    ET.SubElement(obj,'properties',context='').append(copy.deepcopy(relation))
    return name,fields


# Satu pembentuk worksheet dipakai untuk grafik batang, garis, teks, dan heatmap.
def worksheet(parent, name, source, fields, rows, cols, mark, encodings, active):
    sheet=ET.SubElement(parent,'worksheet',name=name)
    text=ET.SubElement(ET.SubElement(ET.SubElement(sheet,'layout-options'),'title'),'formatted-text')
    ET.SubElement(text,'run',bold='true',fontsize='14').text=name
    table=ET.SubElement(sheet,'table')
    view=ET.SubElement(table,'view')
    ET.SubElement(ET.SubElement(view,'datasources'),'datasource',caption=source,name=source)
    dependencies=ET.SubElement(view,'datasource-dependencies',datasource=source)
    used=set(rows+cols+[value for _,value in encodings])
    used.update((field,'None') for field in ['model_version', *FILTER_FIELDS] if field in fields)
    refs={}
    added_fields=set()
    for field, derivation in sorted(used):
        dtype=column_type(field)
        quantitative=derivation!='None' or dtype=='date'
        instance=f'[{"ctd" if derivation=="CountD" else derivation.lower()}:{field}:{"qk" if quantitative else "nk"}]'
        if field not in added_fields:
            added_fields.add(field)
            ET.SubElement(dependencies,'column',datatype=dtype,name='['+field+']',role='measure' if is_measure(field) else 'dimension',
                          type='quantitative' if is_measure(field) else 'ordinal' if dtype=='date' else 'nominal')
        ET.SubElement(dependencies,'column-instance',column='['+field+']',derivation=derivation,
                      name=instance,pivot='key',type='quantitative' if quantitative else 'nominal')
        refs[field,derivation]=f'[{source}].{instance}'
    if 'model_version' in fields:
        f=ET.SubElement(view,'filter',{'class':'categorical','column':refs['model_version','None']})
        ET.SubElement(f,'groupfilter',function='member',level='[none:model_version:nk]',member='"'+active+'"')
    for field in FILTER_FIELDS:
        if field in fields:
            f=ET.SubElement(view,'filter',{'class':'categorical','column':refs[field,'None']})
            ET.SubElement(f,'groupfilter',function='all',level=refs[field,'None'].split('].',1)[1])
    if mark == 'Bar' and rows and cols:
        ET.SubElement(view,'computed-sort',column=refs[rows[0]],direction='DESC',using=refs[cols[-1]])
    ET.SubElement(view,'aggregation',value='true')
    pane=ET.SubElement(ET.SubElement(table,'panes'),'pane',{'selection-relaxation-option':'selection-relaxation-allow'})
    ET.SubElement(ET.SubElement(pane,'view'),'breakdown',value='auto')
    ET.SubElement(pane,'mark',{'class':mark})
    encoding=ET.SubElement(pane,'encodings')
    for channel, field in encodings:
        ET.SubElement(encoding,channel,column=refs[field])
    ET.SubElement(table,'rows').text=' / '.join(refs[field] for field in rows)
    ET.SubElement(table,'cols').text=' / '.join(refs[field] for field in cols)
    ET.SubElement(sheet,'simple-id',uuid='{'+str(uuid4()).upper()+'}')


# Merangkai dashboard menjadi langkah presentasi yang berurutan.
def add_story(dashboards, windows, groups):
    name = 'Story Analisis Berita Nusantara TV'
    story = ET.SubElement(dashboards, 'dashboard', name=name, type='storyboard')
    title = ET.SubElement(ET.SubElement(ET.SubElement(story, 'layout-options'), 'title'), 'formatted-text')
    ET.SubElement(title, 'run', bold='true', fontsize='20', fontcolor='#234E70').text = name
    ET.SubElement(story, 'style')
    ET.SubElement(story, 'size', maxheight='1060', maxwidth='1400', minheight='1060', minwidth='1400')
    zones = ET.SubElement(story, 'zones')
    base = ET.SubElement(zones, 'zone', id='1', **{'type-v2':'layout-basic'}, x='0', y='0', w='100000', h='100000')
    flow = ET.SubElement(base, 'zone', id='2', **{'type-v2':'layout-flow', 'param':'vert', 'removable':'false'}, x='0', y='0', w='100000', h='100000')
    ET.SubElement(flow, 'zone', id='3', **{'type-v2':'title'}, x='0', y='0', w='100000', h='5000')
    ET.SubElement(flow, 'zone', id='4', **{'type-v2':'flipboard-nav', 'paired-zone-id':'5', 'fixed-size':'105', 'is-fixed':'true', 'removable':'false'}, x='0', y='5000', w='100000', h='10000')
    content = ET.SubElement(flow, 'zone', id='5', **{'type-v2':'flipboard', 'paired-zone-id':'4', 'removable':'false'}, x='0', y='15000', w='100000', h='85000')
    flipboard = ET.SubElement(content, 'flipboard', **{'active-id':'1', 'nav-type':'caption', 'show-nav-arrows':'true'})
    points = ET.SubElement(flipboard, 'story-points')
    captions = [
        '1. Ringkasan: berapa berita dan topik yang ditemukan, serta bagaimana trennya?',
        '2. Interpretasi: kata apa yang membentuk topik dan siapa penulisnya?',
        '3. Pendalaman: baca artikel dan bandingkan probabilitas setiap topik.',
        '4. Evaluasi: bandingkan coherence, perplexity, dan keragaman sebelum menilai model.',
    ]
    for index, ((dashboard, _), caption) in enumerate(zip(groups, captions), 1):
        ET.SubElement(points, 'story-point', id=str(index), caption=caption, **{'captured-sheet':dashboard})
    ET.SubElement(story, 'simple-id', uuid='{'+str(uuid4()).upper()+'}')
    ET.SubElement(windows, 'window', {'class':'dashboard', 'name':name, 'maximized':'true'})


# Membuat worksheet, dashboard, dan Story dari CSV hasil pipeline.
def main():
    active=json.loads((DATA/'manifest.json').read_text())['active_model_version']
    root=ET.Element('workbook',{'original-version':'18.1','source-build':'2026.3.0','source-platform':'win','version':'18.1'})
    parent=ET.SubElement(root,'datasources')
    sources={key:datasource(parent,key,filename) for key,filename in SOURCES.items()}
    sheets=ET.SubElement(root,'worksheets')
    specs=[
        ('news',[],[],'Text',[('text',('news_id','CountD'))]),
        ('topics',[],[],'Text',[('text',('topic_id','CountD'))]),
        ('news',[('topic_name','None')],[('news_id','CountD')],'Bar',[]),
        ('topics',[('topic_name','None')],[('article_share','Sum')],'Bar',[]),
        ('news',[('news_id','CountD')],[('publication_date','None')],'Line',[('color',('topic_name','None'))]),
        ('topics',[('topic_name','None')],[('article_count','Sum')],'Bar',[]),
        ('keywords',[('topic_name','None'),('keyword','None')],[('word_probability','Sum')],'Bar',[]),
        ('keywords',[],[('topic_name','None')],'Text',[('text',('keyword','None')),('size',('word_probability','Sum')),('color',('topic_name','None'))]),
        ('distribution',[('news_id','None'),('title','None')],[('distribution_topic_name','None')],'Square',[('color',('probability','Sum'))]),
        ('news',[('author','None')],[('news_id','CountD')],'Bar',[]),
        ('news',[('author','None')],[('topic_name','None')],'Square',[('color',('news_id','CountD')),('text',('news_id','CountD'))]),
        ('news',[('topic_name','None'),('news_id','None'),('title','None')],[],'Text',[('text',('dominant_topic_probability','Avg'))]),
        ('evaluation',[('coherence_cv','Avg')],[('n_topics','None')],'Line',[('color',('experiment','None'))]),
        ('evaluation',[('perplexity','Avg')],[('n_topics','None')],'Line',[('color',('experiment','None'))]),
        ('evaluation',[('topic_diversity','Avg')],[('n_topics','None')],'Line',[('color',('experiment','None'))]),
    ]
    titles=['Total Berita','Total Topik','Distribusi Artikel per Topik','Persentase Topik','Tren Topik Berita',
            'Topik Paling Banyak Dibahas','Keyword Setiap Topik','Word Cloud Setiap Topik','Probabilitas Artikel dan Topik',
            'Penulis Paling Aktif','Topik Berdasarkan Penulis','Daftar Artikel per Topik','Coherence berdasarkan K',
            'Perplexity berdasarkan K','Topic Diversity berdasarkan K']
    for title,(key,rows,cols,mark,encodings) in zip(titles, specs, strict=True):
        source,fields=sources[key]
        worksheet(sheets,title,source,fields,rows,cols,mark,encodings,active)
    dashboards=ET.SubElement(root,'dashboards')
    groups=[('Ringkasan Topik',titles[:6]),('Keyword dan Penulis',[titles[i] for i in [6,7,9,10]]),
            ('Eksplorasi Artikel',[titles[8],titles[11]]),('Evaluasi Model',titles[12:])]
    windows=ET.SubElement(root,'windows',{'source-height':'51'})
    for name,names in groups:
        dashboard=ET.SubElement(dashboards,'dashboard',name=name)
        heading=ET.SubElement(ET.SubElement(ET.SubElement(dashboard,'layout-options'),'title'),'formatted-text')
        ET.SubElement(heading,'run',bold='true',fontsize='20',fontcolor='#234E70').text=name
        ET.SubElement(dashboard,'style')
        ET.SubElement(dashboard,'size',maxheight='900',maxwidth='1400',minheight='900',minwidth='1400',**{'sizing-mode':'fixed'})
        zones=ET.SubElement(dashboard,'zones')
        row_count=(len(names)+1)//2
        height=100000//row_count
        for index,title in enumerate(names):
            ET.SubElement(zones,'zone',name=title,id=str(index+1),x=str((index%2)*50000),
                          y=str((index//2)*height),w='50000',h=str(height))
        window=ET.SubElement(windows,'window',{'class':'dashboard','maximized':'true','name':name})
        viewpoints=ET.SubElement(window,'viewpoints')
        for title in names:
            ET.SubElement(ET.SubElement(viewpoints,'viewpoint',name=title),'zoom',type='entire-view')
    add_story(dashboards, windows, groups)
    # Kartu filter tersedia di worksheet untuk tanggal, penulis, topik, dan versi.
    for title,(key,*_) in zip(titles, specs, strict=True):
        source,fields=sources[key]
        window=ET.SubElement(windows,'window',{'class':'worksheet','name':title})
        strip=ET.SubElement(ET.SubElement(ET.SubElement(window,'cards'),'edge',name='right'),'strip',size='180')
        for field in ['model_version', *FILTER_FIELDS]:
            if field in fields:
                suffix='qk' if column_type(field)=='date' else 'nk'
                ET.SubElement(strip,'card',type='filter',column=f'[{source}].[none:{field}:{suffix}]')
    ET.indent(root)
    output=ROOT/'tableau/Nusantara TV LDA.twb'
    ET.ElementTree(root).write(output,encoding='utf-8',xml_declaration=True)
    print('Workbook LDA:',output)


if __name__ == '__main__':
    main()
