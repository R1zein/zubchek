import { useRef, useState, type PointerEvent } from "react";
import { Button } from "@/components/ui/button";
import { useLanguage } from "@/contexts/LanguageContext";
import { client } from "@/lib/auth";

type Point = [number, number];
type Boxes = Record<string, Point[]>;
const toothIds = ["1.3","1.2","1.1","2.1","2.2","2.3","4.3","4.2","4.1","3.1","3.2","3.3"];
export type FramePreview = { image: string; boxes: Boxes; token: string; original: string };

export async function prepareFrames(original: string): Promise<FramePreview | null> {
  const response = await client.apiCall.invoke({
    url: "/api/v1/analysis/preview?pixel_fallback=true", method: "POST",
    data: { image: original }, options: { timeout: 600_000 },
  });
  if (response.data.mode === "pixel_fallback") return null;
  return { ...response.data, original };
}

export default function ToothReview({ preview, confirm, cancel }: {
  preview: FramePreview; confirm: (boxes: Boxes) => void; cancel: () => void;
}) {
  const ru = useLanguage().lang === "ru";
  const [boxes, setBoxes] = useState(preview.boxes);
  const [editing, setEditing] = useState(false);
  const [selected, select] = useState(Object.keys(boxes)[0]);
  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<{ id: string; vertex?: number; x: number; y: number; points: Point[] } | null>(null);
  const clamp = (x: number) => Math.max(0, Math.min(1, x));
  function assignNumber(id: string) {
    if (id === selected) return;
    const updated = { ...boxes, [id]: boxes[selected] };
    if (boxes[id]) updated[selected] = boxes[id];
    else delete updated[selected];
    setBoxes(updated);
    select(id);
  }
  function start(e: PointerEvent<SVGElement>, id: string, vertex?: number) {
    if (!editing || !svg.current) return;
    e.preventDefault();
    svg.current.setPointerCapture(e.pointerId);
    select(id);
    drag.current = { id, vertex, x: e.clientX, y: e.clientY, points: boxes[id] };
  }
  function move(e: PointerEvent<SVGSVGElement>) {
    const d = drag.current;
    if (!d) return;
    const rect = e.currentTarget.getBoundingClientRect();
    let dx = (e.clientX - d.x) / rect.width, dy = (e.clientY - d.y) / rect.height;
    if (d.vertex === undefined) {
      const xs = d.points.map(p => p[0]), ys = d.points.map(p => p[1]);
      dx = Math.max(-Math.min(...xs), Math.min(1 - Math.max(...xs), dx));
      dy = Math.max(-Math.min(...ys), Math.min(1 - Math.max(...ys), dy));
    }
    const updated = d.points.map(([x,y], i): Point => d.vertex === undefined || i === d.vertex ? [clamp(x+dx),clamp(y+dy)] : [x,y]);
    setBoxes(prev => ({ ...prev, [d.id]: updated }));
  }
  function scale(factor: number) {
    const points = boxes[selected];
    const center = (i: number) => points.reduce((v,p) => v+p[i],0)/points.length;
    const cx=center(0), cy=center(1);
    setBoxes({...boxes, [selected]: points.map(([x,y]) => [clamp(cx+(x-cx)*factor), clamp(cy+(y-cy)*factor)])});
  }
  return <main className="mx-auto max-w-3xl p-4 space-y-4">
    <h1 className="text-xl font-semibold">{ru ? "Проверьте контуры зубов" : "Review tooth outlines"}</h1>
    <div className="relative w-fit mx-auto">
      <img src={preview.image} alt={ru ? "Зубы после баланса белого" : "White-balanced teeth"} className="block max-h-[65vh] max-w-full" />
      <svg ref={svg} viewBox="0 0 1000 1000" preserveAspectRatio="none" className="absolute inset-0 w-full h-full" style={{touchAction: editing ? "none" : "auto"}}
        onPointerMove={move} onLostPointerCapture={() => {drag.current=null;}} onPointerUp={() => {drag.current=null;}}>
        {Object.entries(boxes).map(([id,p]) => <polygon key={id} points={p.map(([x,y])=>[x*1000,y*1000].join(",")).join(" ")}
          fill={editing && selected===id ? "#facc1533" : "transparent"} stroke="#ffda00" strokeWidth="2" vectorEffect="non-scaling-stroke" onPointerDown={e=>start(e,id)} />)}
        {editing && boxes[selected]?.map(([x,y],i)=><circle key={i} cx={1000*x} cy={1000*y} r="9" fill="white" stroke="#9a7100" onPointerDown={e=>start(e,selected,i)} />)}
      </svg>
      {Object.entries(boxes).map(([id, points]) => {
        const [x,y] = points.reduce(([a,b],[px,py]) => [a+px,b+py], [0,0]);
        return <span key={id} className="absolute pointer-events-none -translate-x-1/2 -translate-y-1/2 rounded bg-black/75 px-1 text-xs font-semibold text-yellow-300"
          style={{left: (100*x/points.length)+"%", top: (100*y/points.length)+"%"}}>{id}</span>;
      })}
    </div>
    {editing && <div className="space-y-2"><p>{ru ? "Перетащите рамку для перемещения или белую точку для изменения контура." : "Drag an outline to move it, or a white handle to reshape it."}</p>
      <label>{ru ? "Зуб " : "Tooth "}<select value={selected} onChange={e=>select(e.target.value)}>{Object.keys(boxes).map(id=><option key={id}>{id}</option>)}</select></label>
      <label className="block">{ru ? "Назначить номер FDI " : "Assign FDI number "}<select value={selected} onChange={e=>assignNumber(e.target.value)}>
        {toothIds.map(id=><option key={id} value={id}>{id}{id !== selected && boxes[id] ? (ru ? " — обменять номера" : " — swap numbers") : ""}</option>)}
      </select></label>
      <Button variant="outline" onClick={()=>scale(.95)}>−5%</Button> <Button variant="outline" onClick={()=>scale(1.05)}>+5%</Button>
      <Button variant="ghost" onClick={()=>{setBoxes(preview.boxes); select(Object.keys(preview.boxes)[0]);}}>{ru ? "Сбросить правки" : "Reset edits"}</Button>
    </div>}
    <div className="flex flex-wrap gap-2"><Button variant="outline" onClick={()=>setEditing(!editing)}>{editing ? (ru ? "Готово" : "Done") : (ru ? "Редактировать" : "Edit")}</Button>
    <Button onClick={()=>confirm(boxes)}>{ru ? "Рассчитать индекс" : "Calculate index"}</Button><Button variant="ghost" onClick={cancel}>{ru ? "Отмена" : "Cancel"}</Button></div>
  </main>;
}
