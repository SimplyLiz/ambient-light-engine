package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.field.Algorithms
import java.io.File
import java.util.Locale

/** What one clip produced, for the index page and the metric tables. */
class ClipResult(val clip: Clip, val algos: List<String>, val cuts: Set<Int>, val cellW: Int, val metrics: Map<String, Map<String, Double>>)

object Report {
    private fun num(v: Double) = String.format(Locale.ROOT, "%.4f", v)
    private fun str(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

    fun write(out: File, results: List<ClipResult>) {
        File(out, "metrics.csv").writeText(buildString {
            append("clip,size,transfer,algo,").append(Metrics.columns.joinToString(",")).append('\n')
            for (r in results) for (a in r.algos) {
                append("${r.clip.name},${r.clip.width}x${r.clip.height},${r.clip.transfer},$a,")
                append(Metrics.columns.joinToString(",") { num(r.metrics.getValue(a).getValue(it)) }).append('\n')
            }
        })
        val json = json(results)
        File(out, "metrics.json").writeText(json + "\n")
        File(out, "index.html").writeText(HTML.replace("/*DATA*/null", json))
    }

    private fun json(results: List<ClipResult>): String = buildString {
        append("{\"columns\":[").append(Metrics.columns.joinToString(",") { str(it) }).append("],")
        append("\"algos\":{").append(Algorithms.all.entries.joinToString(",") { "${str(it.key)}:${str(it.value.first)}" }).append("},")
        append("\"clips\":[")
        append(results.joinToString(",") { r ->
            "{\"name\":${str(r.clip.name)},\"width\":${r.clip.width},\"height\":${r.clip.height},\"transfer\":${str(r.clip.transfer.name)}," +
                "\"frames\":${r.clip.frames.size},\"cellW\":${r.cellW},\"cuts\":[${r.cuts.sorted().joinToString(",")}]," +
                "\"algos\":[${r.algos.joinToString(",") { str(it) }}],\"metrics\":{" +
                r.algos.joinToString(",") { a -> "${str(a)}:{" + Metrics.columns.joinToString(",") { "${str(it)}:${num(r.metrics.getValue(a).getValue(it))}" } + "}" } +
                "}}"
        })
        append("]}")
    }

    private val HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Ambient light lab</title>
<style>
body{background:#1c1c20;color:#ddd;font:14px system-ui,sans-serif;margin:16px}
select,button{font:inherit;background:#333;color:#ddd;border:1px solid #555;padding:2px 8px}
#frame{display:block;margin:8px 0;max-width:100%;image-rendering:pixelated}
.tl{position:relative;display:inline-block;margin:2px 0}
.tl img{display:block;image-rendering:pixelated}
.cur{position:absolute;top:0;bottom:0;width:0;border-left:1px solid #fff;pointer-events:none}
table{border-collapse:collapse;margin-top:8px}td,th{border:1px solid #444;padding:2px 6px;text-align:right}
th{background:#2a2a30}td:first-child{text-align:left}.lab{display:inline-block;width:220px;vertical-align:top}
small{color:#999}
</style></head><body>
<div><select id="clip"></select> <button id="prev">◀</button> <input id="slider" type="range" min="0" value="0" style="width:400px">
<button id="next">▶</button> <span id="info"></span> <small>arrow keys step, a click in a timeline jumps</small></div>
<img id="frame">
<div id="tls"></div>
<table id="metrics"></table>
<p><small>Metrics in Oklab x100 (definitions: android/lab/README.md). They describe, they do not pick a winner.</small></p>
<script>
const D=/*DATA*/null;
const sel=document.getElementById('clip'),sl=document.getElementById('slider');
D.clips.forEach((c,i)=>{const o=document.createElement('option');o.value=i;o.textContent=c.name+' ('+c.width+'×'+c.height+', '+c.transfer+')';sel.appendChild(o)});
let ci=0,f=0;
function clip(){return D.clips[ci]}
function load(){const c=clip();sl.max=c.frames-1;f=Math.min(f,c.frames-1);
 const t=document.getElementById('tls');t.innerHTML='';
 c.algos.forEach(a=>{const row=document.createElement('div');
  row.innerHTML='<span class="lab">'+a+' – '+D.algos[a]+'</span><span class="tl"><img src="'+c.name+'/timeline-'+a+'.png"><span class="cur"></span></span>';
  row.querySelector('img').onclick=e=>{f=Math.floor(e.offsetX/c.cellW);show()};t.appendChild(row)});
 const m=document.getElementById('metrics');
 m.innerHTML='<tr><th>Algorithmus</th>'+D.columns.map(k=>'<th>'+k+'</th>').join('')+'</tr>'+
  c.algos.map(a=>'<tr><td>'+a+' '+D.algos[a]+'</td>'+D.columns.map(k=>'<td>'+c.metrics[a][k].toFixed(k=='Y_mean'?4:2)+'</td>').join('')+'</tr>').join('');
 show()}
function show(){const c=clip();sl.value=f;
 document.getElementById('frame').src=c.name+'/frames/f'+String(f).padStart(5,'0')+'.png';
 document.getElementById('info').textContent='Bild '+f+' / '+(c.frames-1)+(c.cuts.includes(f)?'  Schnitt':'');
 document.querySelectorAll('.cur').forEach(e=>e.style.left=(f*c.cellW+c.cellW/2)+'px')}
sel.onchange=()=>{ci=+sel.value;load()};
sl.oninput=()=>{f=+sl.value;show()};
document.getElementById('prev').onclick=()=>{f=Math.max(0,f-1);show()};
document.getElementById('next').onclick=()=>{f=Math.min(clip().frames-1,f+1);show()};
document.onkeydown=e=>{if(e.key=='ArrowLeft'){f=Math.max(0,f-1);show()}else if(e.key=='ArrowRight'){f=Math.min(clip().frames-1,f+1);show()}
 else if(e.key=='ArrowUp'&&ci>0){ci--;sel.value=ci;load()}else if(e.key=='ArrowDown'&&ci<D.clips.length-1){ci++;sel.value=ci;load()}};
load();
</script></body></html>
"""
}
