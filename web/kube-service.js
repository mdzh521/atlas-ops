import {$,all,api,badge,btn,esc,field,modal,notify,read,select,table} from "./base.js";
import {logs} from "./workloads.js";

export const portList=ports=>(ports||[]).map(p=>esc([p.port??"动态",p.protocol||"TCP"].join("/")+(p.targetPort?" → "+p.targetPort:"")+(p.nodePort?" · 节点 "+p.nodePort:""))).join("<br>")||"—";
const labels=obj=>Object.entries(obj||{}).map(([k,v])=>k+"="+v).join(", ");
const types={ClusterIP:"集群内访问 · ClusterIP",Headless:"无头服务 · Headless",NodePort:"节点端口 · NodePort",LoadBalancer:"负载均衡 · LoadBalancer",ExternalName:"外部域名 · ExternalName"};
export function serviceWizard(ns,preview,existing=null,workload=null){
 const s=existing?.spec||{}, type=s.clusterIP==="None"&&s.type==="ClusterIP"?"Headless":s.type||"ClusterIP";
 const initial=existing?.metadata.name||workload?.name||"";
 const ports=s.ports||[];
 modal(existing?"编辑服务 · "+initial:"创建服务",`<form class="stack" id="svcForm">
 <div class="grid">${field("name","服务名称",initial,"text","required maxlength=63 "+(existing?"readonly":""))}${select("type","访问方式",types,type)}</div>
 <div id="svcWarning" role="status" class="note"></div>
 <div id="svcInternal" class="stack">
 ${field("labels","Pod 选择器 · 多个标签用逗号分隔",labels(s.selector||workload?.selector?.matchLabels),"text",'placeholder="app=api, env=prod"')}
 ${select("affinity","会话保持",{None:"不启用",ClientIP:"按客户端 IP"},s.sessionAffinity||"None")}
 <div class="between"><h3>端口映射</h3>${btn("增加端口","addPort")}</div><div id="portRows" class="stack"></div></div>
 <div id="svcExternal">${field("domain","目标域名",s.externalName||"")}</div>
 <small>命名空间 ${esc(ns)} · 表单生成清单后仍可编辑 YAML 和执行服务端预检。</small>
 <button class="primary">预览清单</button></form>`);
 const form=$("#svcForm"), mode=$("[name=type]",form);
 mode.disabled=!!existing;
 function add(p={}){
 const row=document.createElement("div");
 row.className="svcPort";
 row.innerHTML=field("portName","端口名称",p.name||"")+select("protocol","协议",["TCP","UDP","SCTP"],p.protocol||"TCP")+field("port","服务端口",p.port||80,"number","required min=1 max=65535")+field("target","目标端口 / 名称",p.targetPort??p.port??8080,"text","required")+field("nodePort","节点端口 · 可选",p.nodePort||"","number","min=1 max=65535")+'<button type="button" class="link">移除</button>';
 row.original=p;
 $("button",row).onclick=()=>row.remove();
 $("#portRows").append(row);
 }
 function update(){
 const ext=mode.value==="ExternalName", pub=["NodePort","LoadBalancer"].includes(mode.value);
 $("#svcExternal").hidden=!ext; $("#svcInternal").hidden=ext;
 all("input,select",$("#svcInternal")).forEach(el=>el.disabled=ext);
 all("[name=nodePort]",form).forEach(el=>{el.parentElement.hidden=!pub;el.disabled=!pub;});
 $("#svcWarning").textContent=pub?"可能对集群外开放端口。LoadBalancer 还可能创建收费云资源，请核对访问边界。":ext?"通过 DNS 别名指向外部服务，不选择 Pod。":existing?"保留原有服务类型、地址和未修改的高级配置。":"选择器为空时需自行维护后端端点。";
 }
 $("#addPort").onclick=()=>{add();update();};
 if(ports.length)ports.forEach(add);else add({name:"http"});
 mode.onchange=update; update();
 form.onsubmit=e=>{
 e.preventDefault();
 const a=read(form),name=a.name;
 if(!/^[a-z](?:[-a-z0-9]*[a-z0-9])?$/.test(name))return notify("服务名需以小写字母开头，结尾为字母或数字");
 const spec={...s,type:a.type==="Headless"?"ClusterIP":a.type};
 if(a.type==="ExternalName"){
 if(!a.domain||a.domain.includes("/")||a.domain.includes(":"))return notify("请填写目标域名");
 spec.externalName=a.domain;
 }else{
 if(a.type==="Headless")spec.clusterIP="None";
 const pairs=a.labels?a.labels.split(/[,，]/).map(pair=>pair.split("=").map(t=>t.trim())):[];
 if(pairs.some(pair=>pair.length!==2||!pair[0])||new Set(pairs.map(p=>p[0])).size!==pairs.length)return notify("选择器请填写不重复的 键=值");
 spec.selector=Object.fromEntries(pairs);
 spec.sessionAffinity=a.affinity;
 if(a.affinity==="None")delete spec.sessionAffinityConfig;
 const rows=all(".svcPort",form);
 if(!rows.length)return notify("至少添加一个端口");
 spec.ports=rows.map(row=>{
 const v=read(row),p={...row.original,port:v.port,protocol:v.protocol,targetPort:/^\d+$/.test(v.target)?Number(v.target):v.target};
 if(v.portName)p.name=v.portName;else delete p.name;
 if(v.nodePort)p.nodePort=v.nodePort;else delete p.nodePort;
 return p;
 });
 if(spec.ports.some(p=>!p.targetPort||typeof p.targetPort==="number"&&p.targetPort>65535||rows.length>1&&!p.name)||new Set(spec.ports.map(p=>p.name)).size!==rows.length)return notify("请检查目标端口，多端口必须使用不同的名称");
 }
 const obj=existing?{...existing,spec}:{apiVersion:"v1",kind:"Service",metadata:{name,namespace:ns},spec};
 preview({name,yaml:JSON.stringify(obj,null,2)});
 };
}

export async function serviceDetail(base,ns,r,edit,open){
 modal("服务 · "+r.name,'<div class="stack" id="svcDetail" role="status">正在核对端点与工作负载…</div>');
 const box=$("#svcDetail");
 const [slices,pods,ingress,events]=await Promise.allSettled(["EndpointSlice","Pod","Ingress","Event"].map(k=>api(base+k)));
 if(!box.isConnected||!$("#modal").open)return;
 const parts=(slices.value||[]).filter(s=>s.labels["kubernetes.io/service-name"]===r.name);
 const endpoints=parts.flatMap(s=>s.endpoints.map(e=>({...e,slice:s.name,ports:s.ports})));
 const ready=endpoints.filter(e=>e.ready===true&&!e.terminating).length;
 const selector=Object.entries(r.selector||{});
 const items=(pods.value||[]).filter(p=>endpoints.some(e=>e.pod===p.name)||(selector.length&&selector.every(([k,v])=>p.labels[k]===v)));
 const routes=(ingress.value||[]).flatMap(i=>i.routes.filter(x=>x.service===r.name).map(x=>({...x,name:i.name})));
 const related=new Set(["Service/"+r.name,...items.map(p=>"Pod/"+p.name),...parts.map(p=>"EndpointSlice/"+p.name)]);
 const ev=(events.value||[]).filter(e=>related.has(e.involved));
 const ext=r.status==="ExternalName";
 const msg=ext?"外部域名由 DNS 解析":slices.reason?"端点读取失败，无法判断后端状态":!endpoints.length?"没有可见端点，请检查选择器与端点控制器":ready+" / "+endpoints.length+" 个可见端点就绪";
 box.innerHTML=`<div class="between"><div>${badge(r.status)}　${badge(msg,ready?"ok":ext?"":"bad")}</div>${btn("编辑服务","svcEdit")}</div>
 <div class="svcMeta"><div><small>集群内 DNS</small><b>${esc(r.name+"."+ns+".svc")}</b></div><div><small>集群地址</small><b>${esc(r.clusterIPs.join(", ")||"—")}</b></div>
 <div><small>外部地址</small><b>${esc([r.external,...r.externalIPs,...r.ingress].filter(Boolean).join(", ")||(r.status==="LoadBalancer"?"等待分配":"—"))}</b></div><div><small>会话保持 / 外部流量策略</small><b>${esc(r.affinity)} / ${esc(r.traffic||"—")}</b></div></div>
 <div class="row" id="svcTabs">${["访问配置","后端端点","容器组","应用路由","相关事件"].map((t,i)=>btn(t,"svcTab"+i)).join("")}</div>
 <div id="svcBody" class="stack"></div>`;
 $("#svcEdit").onclick=edit;
 const views=[
 ()=>`<h3>端口映射</h3>${table(["名称","协议","服务端口","目标端口","节点端口"],r.ports.map(p=>[esc(p.name||"—"),esc(p.protocol),p.port,esc(p.targetPort),p.nodePort||"—"]),"没有端口映射")}<h3>Pod 选择器</h3><p>${esc(labels(r.selector)||"无选择器")}</p>`,
 ()=>table(["切片","地址 / 端口","状态","目标 Pod","节点"],endpoints.map(e=>[esc(e.slice),esc(e.addresses.join(", "))+"<br>"+portList(e.ports),badge(e.terminating?"终止中":e.ready==null?"未知":e.ready?"就绪":"未就绪",e.ready&&!e.terminating?"ok":""),esc(e.pod||"—"),esc(e.node||"—")]),slices.reason?.message||msg),
 ()=>'<small>标签匹配仅用于排查，实际转发目标请核对端点切片。</small>'+table(["容器组","关联依据","状态","重启","操作"],items.map((p,i)=>[esc(p.name),endpoints.some(e=>e.pod===p.name)?"端点引用":"标签匹配",badge(p.status,p.attention?"bad":"ok"),p.restarts,btn("详情","svcPod"+i,"link")+btn("日志","svcLog"+i,"link")]),pods.reason?.message||"没有可见的匹配 Pod"),
 ()=>table(["Ingress","域名","路径","服务端口"],routes.map((v,i)=>[btn(v.name,"svcIngress"+i,"link"),esc(v.host),esc(v.path),esc(v.port.name||v.port.number)]),ingress.reason?.message||"没有可见的路由指向此服务"),
 ()=>table(["对象","类型","消息"],ev.map(e=>[esc(e.involved),esc(e.status),esc(e.message)]),events.reason?.message||"暂无关联事件")];
 const tabs=all("#svcTabs button");
 tabs.forEach((b,i)=>b.onclick=()=>{
 tabs.forEach(t=>t.setAttribute("aria-pressed",String(t===b)));
 $("#svcBody").innerHTML=views[i]();
 if(i===2)items.forEach((p,j)=>{$("#svcLog"+j).onclick=()=>logs(base,p);$("#svcPod"+j).onclick=()=>open("Pod",p.name);});
 if(i===3)routes.forEach((v,j)=>$("#svcIngress"+j).onclick=()=>open("Ingress",v.name));
 });
 tabs[0].click();
}
