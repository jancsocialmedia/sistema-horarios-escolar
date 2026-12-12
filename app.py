import streamlit as st
import pandas as pd
from ortools.sat.python import cp_model
from fpdf import FPDF
import io
import html
import unicodedata
from difflib import SequenceMatcher
import os
import json
import base64
import re
import urllib.request
import urllib.error
import urllib.parse
import time
import uuid
import hashlib
from datetime import datetime

# ==============================================================================
# 1. CONFIGURAÇÃO DA PÁGINA E ESTADO INICIAL (SESSION STATE)
# ==============================================================================
st.set_page_config(
    page_title="Sistema de Horários Escolares - White Label",
    page_icon="📅",
    layout="wide",
    initial_sidebar_state="expanded"
)

def ler_calendario_pdf(conteudo, ano):
    import pymupdf
    with pymupdf.open(stream=conteudo, filetype="pdf") as doc:
        texto = "\n".join(p.get_text(sort=True) for p in doc)
    registros = []
    # Extrai linhas com datas e descrições; não interpreta cores nem pressupõe suspensão.
    for linha in texto.splitlines():
        for m in re.finditer(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s+([A-Za-zÀ-ÿ][^\n]*)", linha):
            dia, mes, ano_lido, evento = m.groups()
            try:
                data = datetime(int(ano_lido or ano), int(mes), int(dia))
            except ValueError:
                continue
            evento = evento.strip()
            if evento and len(evento) <= 180:
                registros.append({"Data": data.strftime("%d/%m/%Y"), "Evento": evento, "Suspender_Aulas": "Não"})
    df = pd.DataFrame(registros, columns=SCHEMAS["calendario_df"]).drop_duplicates(subset=["Data","Evento"])
    return df, texto

def data_calendario(valor):
    if isinstance(valor,(datetime,pd.Timestamp)):
        if pd.isna(valor):
            raise ValueError("Data vazia.")
        return pd.Timestamp(valor).date().isoformat()
    raw=str(valor).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}",raw):
        return datetime.strptime(raw,"%Y-%m-%d").date().isoformat()
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}",raw):
        return datetime.strptime(raw,"%d/%m/%Y").date().isoformat()
    raise ValueError("Use DD/MM/AAAA ou AAAA-MM-DD.")

def validar_periodo_calendario(inicio,fim):
    if not inicio and not fim:
        return {"inicio":"","fim":""}
    if not inicio or not fim:
        raise ValueError("Informe o início e o fim do período.")
    a,b=data_calendario(inicio),data_calendario(fim)
    if a>b:
        raise ValueError("O início deve anteceder o fim.")
    if (pd.Timestamp(b)-pd.Timestamp(a)).days>366:
        raise ValueError("Cadastre um período letivo de até um ano.")
    return {"inicio":a,"fim":b}

def validar_eventos_calendario(df):
    saida=[]
    for i,r in enumerate(df.to_dict("records"),1):
        try:
            d=data_calendario(r.get("Data"))
            evento=texto_celula(r.get("Evento"))
            susp=texto_celula(r.get("Suspender_Aulas")).casefold()
            if not evento or len(evento)>300:
                raise ValueError("Informe a descrição do evento (até 300 caracteres).")
            if susp not in ("sim","true","1","yes","não","nao","false","0","no"):
                raise ValueError("Indique Sim ou Não para suspensão de aulas.")
            saida.append({"Data":d,"Evento":evento,"Suspender_Aulas":"Sim" if susp in ("sim","true","1","yes") else "Não"})
        except (ValueError,TypeError) as e:
            raise ValueError(f"Linha {i}: {e}") from e
    return pd.DataFrame(saida,columns=SCHEMAS["calendario_df"]).drop_duplicates().sort_values(["Data","Evento"]).reset_index(drop=True)

def calendario_da_unidade(unidade,periodo_principal,eventos_principais,calendarios):
    if unidade.get("situacao")=="operacional":
        return dict(periodo_principal),eventos_principais.copy()
    cal=calendarios.get(unidade["id"],{})
    return dict(cal.get("periodo",{"inicio":"","fim":""})),pd.DataFrame(cal.get("eventos",[]),columns=SCHEMAS["calendario_df"])

def gravar_calendario_unidade(unidade,periodo,eventos,ambiente=None):
    periodo=validar_periodo_calendario(periodo.get("inicio"),periodo.get("fim"))
    eventos=validar_eventos_calendario(eventos)
    if unidade["situacao"]!="operacional" and api_config():
        if not ambiente or ambiente.get("origem")!="independente" or ambiente.get("unidade_id")!=unidade["id"]:
            raise ValueError("Ambiente independente não identificado. Nenhum dado foi salvo.")
        inst=st.session_state["_workspace_loaded"]
        token=token_atual()
        if not st.session_state.get("_edicao_ativa") or not renovar_edicao(inst,token,"Calendário acadêmico"):
            raise ValueError("Reserve a edição antes de confirmar o calendário.")
        revisao=int(ambiente["revisao"])
        dados=dict(ambiente["dados"])
        dados["periodo_letivo"]=periodo
        dados["calendario_df"]=eventos.to_dict("records")
        linhas=api_request("/rest/v1/ambientes_unidades?instituicao_id=eq."+inst+"&unidade_id=eq."+unidade["id"]+"&revisao=eq."+str(revisao),"PATCH",{"dados":dados,"revisao":revisao+1},token,"return=representation")
        if not linhas or linhas[0]["revisao"]!=revisao+1:
            raise ValueError("Revisão alterada por outra sessão. Atualize a página e confira novamente.")
        st.session_state["_aviso_calendario"]="Calendário salvo no ambiente independente de "+unidade["nome"]+"."
        st.rerun()
        return
    anterior=st.session_state.calendarios_unidades.copy()
    periodo_ant=dict(st.session_state.periodo_letivo)
    eventos_ant=st.session_state.calendario_df.copy()
    if unidade["situacao"]=="operacional":
        st.session_state.periodo_letivo=periodo
        st.session_state.calendario_df=eventos
    else:
        novo=dict(anterior)
        novo[unidade["id"]]={"periodo":periodo,"eventos":eventos.to_dict("records")}
        st.session_state.calendarios_unidades=novo
    ok,msg=salvar_em_disco()
    if not ok:
        st.session_state.calendarios_unidades=anterior
        st.session_state.periodo_letivo=periodo_ant
        st.session_state.calendario_df=eventos_ant
        st.error(msg)
    else:
        st.session_state["_aviso_calendario"]="Calendário salvo: "+unidade["nome"]+". "+msg
        st.rerun()

def resumo_dias_calendario(periodo,eventos):
    if not periodo.get("inicio") or not periodo.get("fim"):
        return pd.DataFrame(columns=["Dia","Dias no período","Suspensões","Dias disponíveis"])
    dias=pd.date_range(periodo["inicio"],periodo["fim"],freq="D")
    susp=datas_suspensas(eventos)
    return pd.DataFrame([{"Dia":nome,"Dias no período":sum(d.weekday()==i for d in dias),"Suspensões":sum(d.weekday()==i and d in susp for d in dias),"Dias disponíveis":sum(d.weekday()==i and d not in susp for d in dias)} for i,nome in enumerate(DIAS_SEMANA)])

def datas_suspensas(df):
    datas = set()
    for _, r in df.iterrows():
        if str(r.get("Suspender_Aulas", "")).strip().lower() in ("sim", "true", "1", "yes"):
            raw = str(r.get("Data", "")).strip()
            d = pd.to_datetime(raw, format="%Y-%m-%d" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw) else "%d/%m/%Y", errors="coerce")
            if pd.notna(d):
                datas.add(d.normalize())
    return datas

def time_to_min(t_str):
    """Converte 'HH:MM' para minutos absolutos desde 00:00 (Relógio Único)."""
    h, m = map(int, t_str.split(":"))
    return h * 60 + m

def intervals_overlap(s1, e1, s2, e2):
    """Verifica se dois intervalos [s1, e1) e [s2, e2) em minutos colidem."""
    return max(s1, s2) < min(e1, e2)

DIAS_SEMANA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta"]

# Definição exata das janelas de horário por segmento (Relógio Único)
SLOTS_DEFINICAO = {
    "Fund II Manhã": [
        {"aula": "1ª Aula", "inicio": "07:20", "fim": "08:10"},
        {"aula": "2ª Aula", "inicio": "08:10", "fim": "09:00"},
        # Intervalo 09:00 - 09:20
        {"aula": "3ª Aula", "inicio": "09:20", "fim": "10:10"},
        {"aula": "4ª Aula", "inicio": "10:10", "fim": "11:00"},
        {"aula": "5ª Aula", "inicio": "11:00", "fim": "11:50"},
        {"aula": "6ª Aula", "inicio": "11:50", "fim": "12:40"},
    ],
    "Médio Manhã": [
        {"aula": "1ª Aula", "inicio": "07:20", "fim": "08:10"},
        {"aula": "2ª Aula", "inicio": "08:10", "fim": "09:00"},
        {"aula": "3ª Aula", "inicio": "09:00", "fim": "09:50"},
        # Intervalo 09:50 - 10:10
        {"aula": "4ª Aula", "inicio": "10:10", "fim": "11:00"},
        {"aula": "5ª Aula", "inicio": "11:00", "fim": "11:50"},
        {"aula": "6ª Aula", "inicio": "11:50", "fim": "12:40"},
    ],
    "Fund II Tarde": [
        {"aula": "1ª Aula", "inicio": "13:20", "fim": "14:10"},
        {"aula": "2ª Aula", "inicio": "14:10", "fim": "15:00"},
        {"aula": "3ª Aula", "inicio": "15:00", "fim": "15:50"},
        # Intervalo 15:50 - 16:10
        {"aula": "4ª Aula", "inicio": "16:10", "fim": "17:00"},
        {"aula": "5ª Aula", "inicio": "17:00", "fim": "17:50"},
        {"aula": "6ª Aula", "inicio": "17:50", "fim": "18:40"},
    ]
}

# Cadastros neutros: dados institucionais são importados separadamente.
SCHEMAS = {
    "calendario_df": ["Data","Evento","Suspender_Aulas"],
    "turmas_df": ["Turma","Serie","Segmento","Turno","Sala","Dias_6_Aula"],
    "professores_df": ["Professor","Bloqueio_Manha","Bloqueio_Tarde","Max_Aulas_Dia","Observacoes"],
    "matriz_df": ["Turma","Disciplina","Professor","Aulas_Semana"],
    "plantoes_df": ["Publico","Series_Atendidas","Disciplina","Professor","Dia","Inicio","Fim","Turno_Origem","Sala","Fixar","Professor_Origem"],
    "plantoes_referencia_df": ["Publico","Series_Atendidas","Disciplina","Professor","Dia","Inicio","Fim","Turno_Origem","Sala","Fixar","Professor_Origem"],
    "plantoes_publicados_df": ["Publico","Series_Atendidas","Disciplina","Professor","Dia","Inicio","Fim","Turno_Origem","Sala","Fixar","Professor_Origem"],
    "escolinhas_df": ["Codigo","Modalidade","Unidade","Professor","Dia","Inicio","Fim","Duracao","Vagas","Publico","Sala","Fixar","Sala_Regular","Margem_Antes_Min","Margem_Depois_Min"],
    "escolinhas_publicadas_df": ["Codigo","Modalidade","Unidade","Professor","Dia","Inicio","Fim","Duracao","Vagas","Publico","Sala","Fixar","Sala_Regular","Margem_Antes_Min","Margem_Depois_Min"],
    "compromissos_externos_df": ["Unidade","Professor","Dia","Inicio","Fim","Margem_Antes_Min","Margem_Depois_Min","Atividade"],
    "grade_protegida_df": ["Sala","Turma","Segmento","Turno","Dia","Aula","Horario","Disciplina","Professor"],
    "inscritos_escolinhas_df": ["Carimbo","Aluno","Turma","Codigo_Escolhido"],
    "disponibilidade_df": ["Professor","Dia","Inicio","Fim"],
    "preferencias_df": ["Professor","Dia","Inicio","Fim","Peso"],
    "disponibilidade_substituicoes_df": ["Professor","Dia","Inicio","Fim","Valido_De","Valido_Ate","Observacao"],
    "substituicoes_df": ["ID","Data","Turma","Segmento","Turno","Sala","Horario","Disciplina","Titular","Substituto","Tipo","Minutos","Minutos_Hora_Aula","Motivo","Status","Responsavel","Responsavel_ID","Criado_Em","Atualizado_Em","Atualizado_Por","Revisao_Grade","Unidade_ID","Unidade","Coordenador_ID","Coordenador"],
    "coordenacao_df": ["Professor","Dia","Inicio","Fim"],
    "coordenacao_gerada_df": ["Professor","Dia","Inicio","Fim"],
    "aulas_fixadas_df": ["Turma","Disciplina","Professor","Dia","Horario"],
    "grade_gerada_df": ["Sala","Turma","Segmento","Turno","Dia","Aula","Horario","Disciplina","Professor"],
    "grade_historica_df": ["Sala","Turma","Segmento","Turno","Dia","Aula","Horario","Disciplina","Professor"],
    "grupos_compartilhados_df": ["Grupo","Turmas","Disciplina","Professor","Aulas_Semana","Horarios_Referencia","Fixar_Referencia"],
}
def horarios_configurados():
    return st.session_state.get("horarios_segmentos", SLOTS_DEFINICAO)

def montar_tempos_aula(inicio,duracao,quantidade,pausas=None):
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",str(inicio)):
        raise ValueError("Informe o início em HH:MM.")
    if not 1<=int(duracao)<=180 or int(duracao)!=duracao or not 1<=int(quantidade)<=12 or int(quantidade)!=quantidade:
        raise ValueError("Duração ou quantidade de aulas inválida.")
    pausas=pausas or {}
    if any(not isinstance(k,int) or not 1<=k<quantidade or not isinstance(v,int) or not 0<=v<=180 for k,v in pausas.items()):
        raise ValueError("Intervalo inválido.")
    pos=time_to_min(inicio)
    tempos=[]
    def hhmm(v):
        return f"{v//60:02d}:{v%60:02d}"
    for n in range(1,int(quantidade)+1):
        fim=pos+int(duracao)
        if fim>=1440:
            raise ValueError("Os tempos ultrapassam o fim do dia.")
        tempos.append({"aula":f"{n}ª Aula","inicio":hhmm(pos),"fim":hhmm(fim)})
        pos=fim+pausas.get(n,0)
    return tempos

def redimensionar_tempos_aula(tempos,duracao):
    pausas={i:time_to_min(b["inicio"])-time_to_min(a["fim"]) for i,(a,b) in enumerate(zip(tempos,tempos[1:]),1)}
    return montar_tempos_aula(tempos[0]["inicio"],duracao,len(tempos),pausas)

def validar_horarios_segmentos(config):
    if set(config) != set(SLOTS_DEFINICAO):
        raise ValueError("Segmentos incompatíveis.")
    for segmento, aulas in config.items():
        if len(aulas) != 6:
            raise ValueError(f"{segmento}: informe seis tempos, inclusive o sexto opcional.")
        ultimo = -1
        for i, aula in enumerate(aulas):
            if aula.get("aula") != SLOTS_DEFINICAO[segmento][i]["aula"]:
                raise ValueError("Identificação de tempo inválida.")
            for campo in ("inicio", "fim"):
                if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(aula.get(campo,""))):
                    raise ValueError(f"{segmento}: use HH:MM no tempo {i+1}.")
            ini, fim = time_to_min(aula["inicio"]), time_to_min(aula["fim"])
            if ini < ultimo or fim <= ini:
                raise ValueError(f"{segmento}: tempos sobrepostos ou fora de ordem.")
            ultimo = fim
    return config

def init_session_state():
    if "horarios_segmentos" not in st.session_state:
        st.session_state.horarios_segmentos = json.loads(json.dumps(SLOTS_DEFINICAO))
    if "brand" not in st.session_state:
        st.session_state.brand = {
            "escola_nome": "", "subtitulo": "", "cor_primaria": "#183451",
            "cor_secundaria": "#235C70", "cor_destaque": "#E9B949",
            "logo_bytes": None, "logo_documento_bytes": None,
            "usar_paleta": False,
            "plano": "", "licenca_ativa": False,
        }
    for key, cols in SCHEMAS.items():
        if key not in st.session_state:
            st.session_state[key] = pd.DataFrame(columns=cols)
        elif isinstance(st.session_state[key],pd.DataFrame):
            df = st.session_state[key]
            if any(c not in df.columns for c in cols):
                st.session_state[key] = df.reindex(columns=list(dict.fromkeys(cols+list(df.columns))))
    if "conciliacao_docentes" not in st.session_state:
        st.session_state.conciliacao_docentes = {}
    if "regras" not in st.session_state:
        st.session_state.regras = {"coordenacao_min": 60, "intervalo_min": 90, "bloquear_extensao": False}
    if "periodo_letivo" not in st.session_state:
        st.session_state.periodo_letivo = {"inicio": "", "fim": ""}
    if "calendarios_unidades" not in st.session_state:
        st.session_state.calendarios_unidades = {}
    if "ultima_geracao" not in st.session_state:
        st.session_state.ultima_geracao = None

ARQUIVO_PERSISTENCIA = "estado_sistema_horarios_demo.json"

def serializar_estado_json():
    brand_copy = dict(st.session_state.brand)
    if brand_copy.get("logo_bytes") is not None:
        brand_copy["logo_b64"] = base64.b64encode(brand_copy["logo_bytes"]).decode("utf-8")
    else:
        brand_copy["logo_b64"] = None
    brand_copy.pop("logo_bytes", None)
    logo_doc = brand_copy.pop("logo_documento_bytes", None)
    brand_copy["logo_documento_b64"] = base64.b64encode(logo_doc).decode("utf-8") if logo_doc else None
    payload = {
        "brand": brand_copy,
        "horarios_segmentos": horarios_configurados(),
        "calendario_df": st.session_state.calendario_df.fillna("").to_dict(orient="records"),
        "periodo_letivo": st.session_state.periodo_letivo,
        "turmas_df": st.session_state.turmas_df.to_dict(orient="records"),
        "professores_df": st.session_state.professores_df.to_dict(orient="records"),
        "matriz_df": st.session_state.matriz_df.to_dict(orient="records"),
        "plantoes_df": st.session_state.plantoes_df.to_dict(orient="records"),
        "plantoes_referencia_df": st.session_state.plantoes_referencia_df.to_dict(orient="records"),
        "plantoes_publicados_df": st.session_state.plantoes_publicados_df.to_dict(orient="records"),
        "escolinhas_publicadas_df": st.session_state.escolinhas_publicadas_df.to_dict(orient="records"),
        "compromissos_externos_df": st.session_state.compromissos_externos_df.to_dict(orient="records"),
        "grade_protegida_df": st.session_state.grade_protegida_df.to_dict(orient="records"),
        "escolinhas_df": st.session_state.escolinhas_df.to_dict(orient="records"),
        "inscritos_escolinhas_df": st.session_state.inscritos_escolinhas_df.to_dict(orient="records"),
        "grade_gerada_df": st.session_state.grade_gerada_df.to_dict(orient="records"),
        "grade_historica_df": st.session_state.grade_historica_df.to_dict(orient="records"),
        "grupos_compartilhados_df": st.session_state.grupos_compartilhados_df.to_dict(orient="records"),
        "ultima_geracao": st.session_state.ultima_geracao,
        "regras": st.session_state.regras,
        "conciliacao_docentes": st.session_state.conciliacao_docentes,
        "disponibilidade_df": st.session_state.disponibilidade_df.to_dict(orient="records"),
        "preferencias_df": st.session_state.preferencias_df.to_dict(orient="records"),
        "coordenacao_df": st.session_state.coordenacao_df.to_dict(orient="records"),
        "coordenacao_gerada_df": st.session_state.coordenacao_gerada_df.to_dict(orient="records"),
        "aulas_fixadas_df": st.session_state.aulas_fixadas_df.to_dict(orient="records"),
    }
    for k in ("disponibilidade_substituicoes_df","substituicoes_df"):
        if not st.session_state[k].empty:
            payload[k]=st.session_state[k].to_dict(orient="records")
    if st.session_state.get("calendarios_unidades"):
        payload["calendarios_unidades"]=st.session_state.calendarios_unidades
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)

def restaurar_estado_json(json_str):
    data = json.loads(json_str)
    calendarios=data.get("calendarios_unidades",{})
    if not isinstance(calendarios,dict):
        raise ValueError("Calendários por unidade inválidos.")
    for uid,cal in calendarios.items():
        if not isinstance(uid,str) or str(uuid.UUID(uid))!=uid or not isinstance(cal,dict):
            raise ValueError("Identificador de calendário inválido.")
        periodo=cal.get("periodo",{})
        if not isinstance(periodo,dict) or not isinstance(cal.get("eventos"),list):
            raise ValueError("Estrutura do calendário inválida.")
        validar_periodo_calendario(periodo.get("inicio",""),periodo.get("fim",""))
        validar_eventos_calendario(pd.DataFrame(cal["eventos"],columns=SCHEMAS["calendario_df"]))
    st.session_state.calendarios_unidades=calendarios
    if "brand" in data and isinstance(data["brand"], dict):
        b_data = dict(data["brand"])
        logo_b64 = b_data.pop("logo_b64", None)
        b_data["logo_bytes"] = base64.b64decode(logo_b64) if logo_b64 else None
        logo_doc = b_data.pop("logo_documento_b64", None)
        b_data["logo_documento_bytes"] = base64.b64decode(logo_doc) if logo_doc else None
        st.session_state.brand.update(b_data)
    for opcional in ("disponibilidade_substituicoes_df","substituicoes_df","grupos_compartilhados_df","coordenacao_gerada_df","aulas_fixadas_df","plantoes_referencia_df","plantoes_publicados_df","escolinhas_publicadas_df","compromissos_externos_df","grade_protegida_df"):
        if opcional not in data:
            st.session_state[opcional] = pd.DataFrame(columns=SCHEMAS[opcional])
    for key in SCHEMAS:
        if key in data and isinstance(data[key], list):
            st.session_state[key] = pd.DataFrame(data[key]).reindex(columns=list(dict.fromkeys(SCHEMAS[key] + list(pd.DataFrame(data[key]).columns)))) if data[key] else pd.DataFrame(columns=SCHEMAS[key])
    if isinstance(data.get("horarios_segmentos"), dict):
        st.session_state.horarios_segmentos = validar_horarios_segmentos(data["horarios_segmentos"])
    if isinstance(data.get("periodo_letivo"), dict):
        st.session_state.periodo_letivo.update(data["periodo_letivo"])
    if isinstance(data.get("regras"), dict):
        st.session_state.regras.update(data["regras"])
    conciliacao = data.get("conciliacao_docentes", {})
    if not isinstance(conciliacao,dict) or any(not isinstance(k,str) or not isinstance(v,dict) or not isinstance(v.get("destino"),str) or v.get("tipo") not in ("Identificação","Substituição") for k,v in conciliacao.items()):
        raise ValueError("Conciliação docente inválida.")
    st.session_state.conciliacao_docentes = conciliacao
    if "ultima_geracao" in data:
        st.session_state.ultima_geracao = data["ultima_geracao"]

def api_config():
    try:
        return str(st.secrets["SUPABASE_URL"]).rstrip("/"), str(st.secrets["SUPABASE_PUBLISHABLE_KEY"])
    except (KeyError, FileNotFoundError):
        return None

def api_request(path, method="GET", body=None, token=None, prefer=None):
    url, key = api_config()
    if not url.startswith("https://") or not (key.startswith("sb_publishable_") or key.startswith("eyJ")):
        raise RuntimeError("Configuração inválida")
    headers = {"apikey": key, "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if prefer:
        headers["Prefer"] = prefer
    if token and st.session_state.get("_sessao_edicao"):
        headers["X-Edit-Session"] = str(st.session_state["_sessao_edicao"])
    req = urllib.request.Request(url + path, data=json.dumps(body, allow_nan=False).encode() if body is not None else None, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read()
        return json.loads(raw) if raw else None

def token_atual():
    auth = st.session_state.get("_auth")
    if not auth:
        raise RuntimeError("Sessão não autenticada")
    if time.time() >= auth["_expires"] - 90:
        novo = api_request("/auth/v1/token?grant_type=refresh_token", "POST", {"refresh_token": auth["refresh_token"]})
        novo["_expires"] = time.time() + novo["expires_in"]
        st.session_state["_auth"] = novo
        auth = novo
    return auth["access_token"]

def situacao_licenca(licenca,agora=None):
    agora = pd.Timestamp.now(tz="UTC") if agora is None else pd.Timestamp(agora)
    if not licenca:
        return "Sem licença"
    modo=licenca.get("modalidade")
    if modo=="piloto":
        return "Piloto"
    if modo=="suspensa":
        return "Suspensa"
    if modo not in ("demonstracao","mensal"):
        return "Sem licença"
    inicio=pd.to_datetime(licenca.get("inicio_em"),utc=True,errors="coerce")
    fim=pd.to_datetime(licenca.get("validade_ate"),utc=True,errors="coerce")
    if pd.isna(inicio) or pd.isna(fim) or agora<inicio:
        return "Pendente"
    if agora>=fim:
        return "Vencida"
    return "Demonstração" if modo=="demonstracao" else "Ativa"

def painel_comercial(token,usuario):
    st.title("Administração comercial")
    st.caption("Painel exclusivo da proprietária. Não dá acesso aos horários das instituições sem vínculo próprio.")
    inst=api_request("/rest/v1/instituicoes?select=id,nome&order=nome",token=token) or []
    lic=api_request("/rest/v1/licencas_institucionais?select=*",token=token) or []
    membros=api_request("/rest/v1/instituicao_membros?select=instituicao_id,usuario_id,papel",token=token) or []
    por_id={l["instituicao_id"]:l for l in lic}
    linhas=[]
    for i in inst:
        l=por_id.get(i["id"],{})
        linhas.append({"Instituição":i["nome"],"Situação":situacao_licenca(l),"Usuários":sum(m["instituicao_id"]==i["id"] for m in membros),"Limite":l.get("limite_usuarios",0),"Unidades contratadas":l.get("limite_unidades",0),"Mensalidade (R$)":l.get("mensalidade_centavos",0)/100,"Vencimento":pd.Timestamp(l["validade_ate"]).tz_convert("America/Sao_Paulo").strftime("%d/%m/%Y %H:%M") if l.get("validade_ate") else "—","Origem":l.get("origem","—")})
    c=st.columns(4)
    c[0].metric("Instituições",len(inst))
    c[1].metric("Mensais ativas",sum(x["Situação"]=="Ativa" for x in linhas))
    c[2].metric("Em teste",sum(x["Situação"]=="Demonstração" for x in linhas))
    c[3].metric("Vencidas / suspensas",sum(x["Situação"] in ("Vencida","Suspensa","Sem licença") for x in linhas))
    if linhas:
        st.dataframe(pd.DataFrame(linhas),hide_index=True,use_container_width=True)
        st.caption("Valores cadastrados são contratuais, não confirmação de receita recebida. A cobrança Hotmart ainda não está conectada.")
    with st.expander("Cadastrar instituição"):
        nome=st.text_input("Nome da instituição",key="com_nova_inst")
        if st.button("Criar instituição sem licença",disabled=not nome.strip(),key="com_criar_inst"):
            if len(nome.strip())>200:
                st.error("Use até 200 caracteres.")
            else:
                api_request("/rest/v1/instituicoes","POST",{"id":str(uuid.uuid4()),"nome":nome.strip()},token,"return=representation")
                st.rerun()
    if not inst:
        return
    nomes={i["id"]:i["nome"] for i in inst}
    escolhido=st.selectbox("Instituição para administrar",list(nomes),format_func=lambda i:nomes[i],key="com_inst")
    l=por_id.get(escolhido,{})
    vinculados=[m for m in membros if m["instituicao_id"]==escolhido]
    st.markdown("#### Licença e capacidade")
    st.info("Situação atual: "+situacao_licenca(l))
    with st.form("com_licenca_"+escolhido):
        modos={"piloto":"Piloto interno (sem vencimento)","demonstracao":"Demonstração (72 horas a partir da liberação)","mensal":"Assinatura mensal","suspensa":"Suspensa"}
        modo=st.selectbox("Modalidade",list(modos),index=list(modos).index(l.get("modalidade","suspensa")),format_func=lambda v:modos[v])
        limite=st.number_input("Usuários contratados",min_value=max(1,len(vinculados)),max_value=1000,step=1,value=max(1,len(vinculados),int(l.get("limite_usuarios",1))))
        unidades=st.number_input("Unidades contratadas (registro comercial)",min_value=1,max_value=1000,step=1,value=int(l.get("limite_unidades",1)))
        valor=st.number_input("Mensalidade (R$)",min_value=0.0,step=10.0,format="%.2f",value=float(l.get("mensalidade_centavos",0))/100)
        renovar=st.checkbox("Iniciar novo período / renovar",value=False,help="Demonstração: 72 horas contadas da liberação. Assinatura: informe a data final confirmada no pagamento.")
        hoje=pd.Timestamp.now(tz="America/Sao_Paulo").date()
        prazo=(pd.Timestamp(l["validade_ate"]).tz_convert("America/Sao_Paulo").date() if l.get("validade_ate") else (pd.Timestamp(hoje)+pd.DateOffset(months=1)).date())
        fim=st.date_input("Data final da assinatura mensal (até 23h59)",value=prazo)
        confirmar=st.checkbox("Confirmo a alteração desta licença.")
        salvar=st.form_submit_button("Salvar licença",disabled=False)
    if salvar:
        if not confirmar:
            st.error("Confirme a alteração.")
        elif l.get("origem")=="hotmart":
            st.error("Licenças vinculadas à Hotmart precisam de procedimento de conciliação próprio.")
        else:
            agora=pd.Timestamp.now(tz="UTC")
            novo_periodo=renovar or modo!=l.get("modalidade")
            inicio=agora.isoformat() if novo_periodo else l.get("inicio_em",agora.isoformat())
            if modo=="demonstracao":
                validade=(agora+pd.Timedelta(hours=72)).isoformat() if novo_periodo else l.get("validade_ate")
            elif modo=="mensal":
                validade=(pd.Timestamp(fim,tz="America/Sao_Paulo")+pd.Timedelta(days=1)).isoformat() if novo_periodo else l.get("validade_ate")
            else:
                validade=None
            if modo in ("mensal","demonstracao") and (not validade or pd.Timestamp(validade)<=pd.Timestamp(inicio)):
                st.error("Validade deve ser posterior à data inicial.")
            else:
                corpo={"instituicao_id":escolhido,"modalidade":modo,"limite_usuarios":int(limite),"limite_unidades":int(unidades),"mensalidade_centavos":int(round(valor*100)),"inicio_em":inicio,"validade_ate":validade,"origem":"manual"}
                if l:
                    # Comparação de revisão evita substituir uma renovação concorrente.
                    filtro=urllib.parse.quote(str(l["atualizado_em"]),safe="")
                    res=api_request("/rest/v1/licencas_institucionais?instituicao_id=eq."+escolhido+"&atualizado_em=eq."+filtro,"PATCH",corpo,token,"return=representation")
                else:
                    res=api_request("/rest/v1/licencas_institucionais","POST",corpo,token,"return=representation")
                if not res:
                    st.error("Não foi possível confirmar a alteração. Atualize a página.")
                else:
                    st.rerun()
    st.markdown("#### Usuários autorizados")
    st.caption("O limite é aplicado no banco. Por enquanto, o cadastro da conta de autenticação é feito pelo administrador no Supabase; use o identificador da conta para vinculá-la. Não compartilhe senhas.")
    st.metric("Vagas utilizadas",str(len(vinculados))+" / "+str(l.get("limite_usuarios",0)))
    if vinculados:
        st.dataframe(pd.DataFrame(vinculados)[["usuario_id","papel"]],hide_index=True,use_container_width=True)
    with st.expander("Vincular conta existente"):
        uid=st.text_input("ID da conta (UUID)",key="com_uid_"+escolhido)
        papel=st.selectbox("Permissão",["admin","editor","leitor"],format_func=lambda p:{"admin":"Administrador institucional","editor":"Editor","leitor":"Consulta"}[p],key="com_papel_"+escolhido)
        if st.button("Autorizar usuário",disabled=not l or len(vinculados)>=l.get("limite_usuarios",0) or not uid.strip(),key="com_autorizar"):
            try:
                uid=str(uuid.UUID(uid.strip()))
                api_request("/rest/v1/instituicao_membros","POST",{"instituicao_id":escolhido,"usuario_id":uid,"papel":papel},token,"return=representation")
                st.rerun()
            except Exception:
                st.error("Conta inexistente, vínculo duplicado ou limite contratado atingido.")
    removiveis=[m["usuario_id"] for m in vinculados if m["usuario_id"]!=usuario]
    if removiveis:
        with st.expander("Revogar acesso"):
            alvo=st.selectbox("Conta autorizada",removiveis,key="com_revogar_"+escolhido)
            conf=st.checkbox("Confirmo a remoção do acesso desta conta.",key="com_revogar_confirmar_"+escolhido)
            if st.button("Revogar acesso",disabled=not conf):
                api_request("/rest/v1/instituicao_membros?instituicao_id=eq."+escolhido+"&usuario_id=eq."+alvo,"DELETE",token=token)
                st.rerun()

def sessao_edicao():
    if "_sessao_edicao" not in st.session_state:
        st.session_state["_sessao_edicao"]=str(uuid.uuid4())
    return st.session_state["_sessao_edicao"]

def liberar_edicao(inst=None,remover_presenca=False):
    if not api_config() or not st.session_state.get("_sessao_edicao"):
        return
    inst=inst or st.session_state.get("_workspace_loaded")
    if not inst:
        return
    filtro="instituicao_id=eq."+str(uuid.UUID(inst))+"&sessao_id=eq."+sessao_edicao()
    token=token_atual()
    api_request("/rest/v1/edicao_institucional?"+filtro,"DELETE",token=token)
    if remover_presenca:
        api_request("/rest/v1/presenca_institucional?"+filtro,"DELETE",token=token)
    st.session_state["_edicao_ativa"]=False

def consultar_edicao(inst,token):
    linhas=api_request("/rest/v1/edicao_institucional?select=*&instituicao_id=eq."+inst,token=token) or []
    if linhas and pd.Timestamp(linhas[0]["expira_em"])>pd.Timestamp.now(tz="UTC"):
        return linhas[0]
    return None

def renovar_edicao(inst,token,modulo):
    sid=sessao_edicao()
    linhas=api_request("/rest/v1/edicao_institucional?instituicao_id=eq."+inst+"&sessao_id=eq."+sid,"PATCH",{"modulo":modulo},token,"return=representation") or []
    return bool(linhas and linhas[0]["sessao_id"]==sid)

def reservar_edicao(inst,token,modulo):
    sid=sessao_edicao()
    uid=st.session_state["_auth"]["user"]["id"]
    dados={"instituicao_id":inst,"sessao_id":sid,"usuario_id":uid,"modulo":modulo}
    try:
        linhas=api_request("/rest/v1/edicao_institucional?on_conflict=instituicao_id","POST",dados,token,"resolution=merge-duplicates,return=representation") or []
        return bool(linhas and linhas[0]["sessao_id"]==sid)
    except urllib.error.HTTPError as e:
        if e.code in (400,403,409,423):
            return False
        raise

def painel_presenca():
    if not api_config():
        st.session_state["_edicao_ativa"]=True
        return
    inst=st.session_state.get("_workspace_loaded")
    if not inst:
        return
    anterior=bool(st.session_state.get("_edicao_ativa"))
    try:
        token=token_atual()
        sid=sessao_edicao()
        modulo=str(st.session_state.get("modulo_atual","Consulta"))[:120]
        uid=st.session_state["_auth"]["user"]["id"]
        dados={"instituicao_id":inst,"sessao_id":sid,"usuario_id":uid,"modulo":modulo}
        api_request("/rest/v1/presenca_institucional?on_conflict=instituicao_id,sessao_id","POST",dados,token,"resolution=merge-duplicates,return=minimal")
        atual=consultar_edicao(inst,token)
        minha=bool(atual and atual["sessao_id"]==sid and atual["usuario_id"]==uid)
        if minha:
            minha=renovar_edicao(inst,token,modulo)
        st.session_state["_edicao_ativa"]=minha
        st.markdown("### Edição e presença")
        if minha:
            st.success("Você reservou a edição da instituição.")
            if st.button("Liberar edição",key="liberar_edicao"):
                if serializar_estado_json()!=st.session_state.get("_saved_state"):
                    st.warning("Há alterações não gravadas. Salve ou baixe o backup antes de liberar.")
                else:
                    liberar_edicao(inst)
                    st.rerun()
        elif atual:
            st.warning(str(atual["nome_exibicao"])+" está editando: "+str(atual["modulo"]))
            st.caption("Consulta liberada. Aguarde a liberação ou a expiração da reserva.")
        elif st.session_state.get("_papel_workspace") in ("admin","editor"):
            if st.button("Iniciar edição",key="reservar_edicao",type="primary",use_container_width=True):
                if serializar_estado_json()!=st.session_state.get("_saved_state"):
                    st.warning("Há alterações locais. Baixe o backup antes de recarregar a instituição.")
                else:
                    if reservar_edicao(inst,token,modulo):
                        # Recarrega a revisão atual antes de abrir as telas de edição.
                        st.session_state["_edicao_ativa"]=True
                        st.session_state.pop("_workspace_loaded",None)
                        st.rerun()
                    else:
                        st.warning("Outra sessão reservou a edição. Atualize o painel.")
        else:
            st.caption("Acesso de consulta.")
        pessoas=api_request("/rest/v1/presenca_institucional?select=sessao_id,usuario_id,nome_exibicao,modulo,ultimo_sinal&instituicao_id=eq."+inst+"&order=ultimo_sinal.desc&limit=100",token=token) or []
        limite=pd.Timestamp.now(tz="UTC")-pd.Timedelta(minutes=3)
        presentes=[p for p in pessoas if pd.Timestamp(p["ultimo_sinal"])>limite]
        st.caption(f"{len({p['usuario_id'] for p in presentes})} usuário(s) ativo(s) • {len(presentes)} sessão(ões)")
        with st.expander("Sessões conectadas",expanded=False):
            for p in presentes:
                editando=bool(atual and p["sessao_id"]==atual["sessao_id"])
                st.text(str(p["nome_exibicao"])+(" (você)" if p["sessao_id"]==sid else "")+" — "+("Editando" if editando else "Consultando"))
                st.caption(str(p["modulo"]))
            st.caption("Atualização a cada 30 segundos. Reserva expira após 8 minutos sem renovação.")
        if anterior!=minha:
            st.rerun()
    except Exception:
        st.session_state["_edicao_ativa"]=False
        st.warning("Não foi possível confirmar a reserva de edição. Gravações serão bloqueadas até reconectar.")

def entrar_workspace():
    if not api_config():
        st.warning("Ambiente temporário: configure SUPABASE_URL e SUPABASE_PUBLISHABLE_KEY nos Secrets do Streamlit. Não insira dados pessoais neste modo.")
        return
    if "_auth" not in st.session_state:
        st.title("Sistema de Horários Escolares")
        st.subheader("Acesso institucional")
        with st.form("login_institucional", clear_on_submit=True):
            email = st.text_input("E-mail")
            senha = st.text_input("Senha", type="password")
            entrar = st.form_submit_button("Entrar")
        if entrar:
            try:
                auth = api_request("/auth/v1/token?grant_type=password", "POST", {"email":email.strip(),"password":senha})
                auth["_expires"] = time.time() + auth["expires_in"]
                st.session_state["_auth"] = auth
                st.rerun()
            except Exception:
                st.error("Não foi possível entrar. Confira as credenciais e a configuração.")
        st.stop()
    if st.sidebar.button("Atualizar página", key="atualizar_auth", use_container_width=True):
        if st.session_state.get("_workspace_loaded") and serializar_estado_json()!=st.session_state.get("_saved_state"):
            st.sidebar.warning("Salve ou baixe o backup das alterações locais antes de atualizar.")
        else:
            st.session_state.pop("_workspace_loaded",None)
            st.rerun()
    if st.sidebar.button("Sair da conta", key="sair_auth"):
        try:
            liberar_edicao(remover_presenca=True)
            api_request("/auth/v1/logout", "POST", token=token_atual())
        except Exception:
            pass
        st.session_state.clear()
        st.rerun()
    try:
        token = token_atual()
        usuario=str(uuid.UUID(st.session_state["_auth"]["user"]["id"]))
        gestor=bool(api_request("/rest/v1/administradores_plataforma?select=usuario_id&usuario_id=eq."+usuario,token=token))
        if gestor:
            ambiente=st.sidebar.radio("Ambiente",["Instituição","Administração comercial"],key="_ambiente")
            if ambiente=="Administração comercial":
                if st.session_state.get("_workspace_loaded"):
                    liberar_edicao(remover_presenca=True)
                painel_comercial(token,usuario)
                st.stop()
        membros = api_request("/rest/v1/instituicao_membros?select=instituicao_id,papel,instituicoes(nome)&usuario_id=eq."+usuario, token=token) or []
        editores = [m for m in membros if m["papel"] in ("admin","editor","leitor")]
        if not editores:
            st.warning("Conta sem vínculo institucional. Solicite autorização ao administrador.")
            st.stop()
        ids = [m["instituicao_id"] for m in editores]
        nomes = {m["instituicao_id"]:m["instituicoes"]["nome"] for m in editores}
        escolhido = st.sidebar.selectbox("Instituição", ids, format_func=lambda v: nomes[v], key="_workspace")
        licencas=api_request("/rest/v1/licencas_institucionais?select=*&instituicao_id=eq."+escolhido,token=token) or []
        licenca=licencas[0] if licencas else {}
        situacao=situacao_licenca(licenca)
        if situacao not in ("Piloto","Demonstração","Ativa"):
            for k in list(st.session_state.keys()):
                if k not in ("_auth","_workspace","_ambiente"):
                    del st.session_state[k]
            st.title("Licença "+situacao.lower())
            st.warning("O acesso operacional está bloqueado. Os dados da instituição permanecem armazenados. Solicite renovação ou a orientação administrativa para recuperação dos dados.")
            st.stop()
        st.sidebar.caption("Licença: "+situacao)
        if licenca.get("validade_ate"):
            restante=pd.Timestamp(licenca["validade_ate"])-pd.Timestamp.now(tz="UTC")
            fim=pd.Timestamp(licenca["validade_ate"]).tz_convert("America/Sao_Paulo")
            st.sidebar.caption("Vencimento: "+fim.strftime("%d/%m/%Y %H:%M"))
            if restante<=pd.Timedelta(days=7):
                st.sidebar.warning("Licença próxima do vencimento. Renove e baixe seu backup antes do bloqueio.")
        st.session_state["_licenca_situacao"]=situacao
        if st.session_state.get("_workspace_loaded") != escolhido:
            anterior_inst=st.session_state.get("_workspace_loaded")
            if anterior_inst and anterior_inst!=escolhido:
                liberar_edicao(anterior_inst,remover_presenca=True)
            # Não herdar dados de outro usuário/instituição.
            for k in list(st.session_state.keys()):
                if k not in ("_auth","_workspace","_ambiente","_licenca_situacao","_sessao_edicao","_edicao_ativa","_unidade_selecao"):
                    del st.session_state[k]
            init_session_state()
            linhas = api_request("/rest/v1/instituicao_estado?select=dados,revisao,atualizado_em&instituicao_id=eq." + escolhido, token=token)
            if linhas:
                restaurar_estado_json(json.dumps(linhas[0]["dados"]))
            st.session_state["_rev"] = linhas[0]["revisao"] if linhas else 0
            st.session_state["_ultima_gravacao"] = linhas[0]["atualizado_em"] if linhas else None
            st.session_state["_workspace_loaded"] = escolhido
            st.session_state["_saved_state"] = serializar_estado_json()
        st.session_state["_papel_workspace"] = next(m["papel"] for m in editores if m["instituicao_id"] == escolhido)
        sessao_edicao()
        st.sidebar.caption("Conectado ao banco privado")
    except Exception:
        st.error("Não foi possível carregar a instituição com segurança. Tente sair e entrar novamente.")
        st.stop()

# Uma prévia por usuário, instituição e módulo. Nunca integra a grade oficial
# ou a revisão principal até que o usuário confirme a publicação.
def hash_estado_previa(snapshot):
    def canonico(v):
        if isinstance(v,dict):
            return {k:canonico(x) for k,x in v.items()}
        if isinstance(v,list):
            return [canonico(x) for x in v]
        if isinstance(v,float) and v.is_integer():
            return int(v)
        return v
    dados=canonico(json.loads(snapshot,parse_constant=lambda _:None))
    return hashlib.sha256(json.dumps(dados,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest()

def quadro_previa(df):
    return json.loads(df.to_json(orient="split",index=False,force_ascii=False,date_format="iso"))

def restaurar_quadro_previa(quadro):
    return pd.DataFrame(quadro["data"],columns=quadro["columns"])

def filtro_previa(modulo):
    inst=str(uuid.UUID(st.session_state["_workspace_loaded"]))
    uid=str(uuid.UUID(st.session_state["_auth"]["user"]["id"]))
    if modulo not in ("regular","acompanhamento"):
        raise ValueError("Módulo inválido.")
    return "instituicao_id=eq."+inst+"&usuario_id=eq."+uid+"&modulo=eq."+modulo

def chave_previa(modulo):
    return "_previa_grade" if modulo=="regular" else "_previa_ap"

def salvar_previa(modulo,previa):
    previa["hash_base"]=hash_estado_previa(serializar_estado_json())
    previa["rev"]=int(st.session_state.get("_rev",0) or 0)
    previa["geracao_id"]=str(uuid.uuid4())
    previa["persistida"]=False
    st.session_state[chave_previa(modulo)]=previa
    st.session_state["_buscou_previa_"+modulo]=True
    if not api_config():
        return False,"Prévia disponível apenas nesta sessão. Baixe o Excel antes de sair."
    try:
        if previa["rev"]<=0 or hash_estado_previa(st.session_state.get("_saved_state","{}"))!=previa["hash_base"]:
            return False,"Salve os cadastros antes de calcular uma prévia permanente. Esta proposta ficou apenas na sessão."
        campos=("grade","coord","diff") if modulo=="regular" else ("df",)
        conteudo={k:quadro_previa(previa[k]) for k in campos}
        for k in ("modo","iguais","msg","salas","preferir_proximidade"):
            if k in previa:
                conteudo[k]=previa[k]
        corpo={"instituicao_id":st.session_state["_workspace_loaded"],"usuario_id":st.session_state["_auth"]["user"]["id"],"modulo":modulo,"geracao_id":previa["geracao_id"],"revisao_base":previa["rev"],"hash_base":previa["hash_base"],"conteudo":conteudo}
        linhas=api_request("/rest/v1/previas_calculo?on_conflict=instituicao_id,usuario_id,modulo","POST",corpo,token_atual(),"resolution=merge-duplicates,return=representation")
        if not linhas or linhas[0]["geracao_id"]!=previa["geracao_id"]:
            raise RuntimeError("Gravação não confirmada")
        previa["persistida"]=True
        previa["atualizado_em"]=linhas[0]["atualizado_em"]
        return True,"Prévia salva no banco privado. Você pode fechar o navegador e recuperá-la."
    except Exception:
        return False,"Não foi possível confirmar o rascunho no banco. Baixe o Excel antes de sair. Confira a conexão e a revisão dos cadastros."

def recuperar_previa(modulo,forcar=False):
    chave=chave_previa(modulo)
    if not api_config() or (not forcar and st.session_state.get("_buscou_previa_"+modulo)):
        return st.session_state.get(chave)
    try:
        linhas=api_request("/rest/v1/previas_calculo?select=*&"+filtro_previa(modulo),token=token_atual()) or []
        if linhas:
            r=linhas[0]
            p=dict(r["conteudo"])
            for k in (("grade","coord","diff") if modulo=="regular" else ("df",)):
                p[k]=restaurar_quadro_previa(p[k])
            p.update(hash_base=r["hash_base"],rev=r["revisao_base"],geracao_id=r["geracao_id"],persistida=True,atualizado_em=r["atualizado_em"])
            st.session_state[chave]=p
        elif forcar:
            st.session_state.pop(chave,None)
        st.session_state["_buscou_previa_"+modulo]=True
    except Exception:
        st.warning("Não foi possível recuperar a prévia salva. Use Atualizar rascunho para tentar novamente.")
    return st.session_state.get(chave)

def previa_compativel(previa,snapshot,revisao):
    return bool(previa and previa.get("rev")==revisao and previa.get("hash_base")==hash_estado_previa(snapshot))

def previa_publicavel(previa):
    if not previa_compativel(previa,serializar_estado_json(),int(st.session_state.get("_rev",0) or 0)):
        return False,"Os cadastros foram alterados. Calcule uma nova proposta."
    if not api_config():
        return True,""
    try:
        linhas=api_request("/rest/v1/instituicao_estado?select=revisao&instituicao_id=eq."+st.session_state["_workspace_loaded"],token=token_atual()) or []
        if len(linhas)!=1 or linhas[0]["revisao"]!=previa["rev"]:
            return False,"A revisão do banco mudou. Entre novamente na instituição e recalcule."
        if previa.get("persistida"):
            atual=api_request("/rest/v1/previas_calculo?select=geracao_id&"+filtro_previa("regular" if "grade" in previa else "acompanhamento"),token=token_atual()) or []
            if len(atual)!=1 or atual[0]["geracao_id"]!=previa["geracao_id"]:
                return False,"A prévia foi substituída ou descartada em outra sessão. Atualize o rascunho."
        return True,""
    except Exception:
        return False,"Não foi possível verificar a revisão e a prévia no banco. Nada foi publicado."

def descartar_previa(modulo,previa):
    try:
        if previa.get("persistida") and api_config():
            gid=str(uuid.UUID(previa["geracao_id"]))
            linhas=api_request("/rest/v1/previas_calculo?"+filtro_previa(modulo)+"&geracao_id=eq."+gid,"DELETE",token=token_atual(),prefer="return=representation")
            if not linhas:
                return False
        st.session_state.pop(chave_previa(modulo),None)
        st.session_state["_buscou_previa_"+modulo]=False
        return True
    except Exception:
        return False

def status_previa(previa):
    if previa.get("persistida"):
        hora=pd.Timestamp(previa["atualizado_em"]).tz_convert("America/Sao_Paulo").strftime("%d/%m/%Y às %H:%M")
        st.success("Rascunho salvo no banco privado em "+hora+".")
    else:
        st.warning("Rascunho somente nesta sessão. Baixe uma cópia antes de fechar.")

def salvar_em_disco():
    if not api_config():
        return True, "Salvo nesta sessão. Baixe um backup para conservar os dados."
    try:
        atual = serializar_estado_json()
        if atual == st.session_state.get("_saved_state") and st.session_state.get("_rev", 0) > 0:
            return True, "Sem alterações pendentes."
        # JSON estrito para Postgres; substitui NaN de células vazias por null.
        dados = json.loads(atual, parse_constant=lambda _: None)
        inst = st.session_state["_workspace_loaded"]
        rev = st.session_state["_rev"]
        token = token_atual()
        if not st.session_state.get("_edicao_ativa") or not renovar_edicao(inst,token,str(st.session_state.get("modulo_atual","Edição"))[:120]):
            return False,"Edição não reservada nesta sessão. Nenhum dado foi gravado."
        corpo = {"dados":dados,"revisao":rev+1,"atualizado_em":datetime.now().astimezone().isoformat()}
        if rev == 0:
            corpo["instituicao_id"] = inst
            linhas = api_request("/rest/v1/instituicao_estado", "POST", corpo, token, "return=representation")
        else:
            linhas = api_request("/rest/v1/instituicao_estado?instituicao_id=eq."+inst+"&revisao=eq."+str(rev), "PATCH", corpo, token, "return=representation")
        if not linhas:
            raise RuntimeError("Conflito de revisão")
        st.session_state["_rev"] = linhas[0]["revisao"]
        st.session_state["_ultima_gravacao"] = linhas[0]["atualizado_em"]
        st.session_state["_saved_state"] = atual
        return True, "Salvo no banco de dados."
    except Exception:
        st.error("Não foi possível gravar no banco. Pode haver uma alteração concorrente ou falha de conexão. Baixe o backup antes de sair.")
        return False, "Alterações apenas na sessão; banco não confirmado."

def carregar_de_disco_se_existir():
    entrar_workspace()

def hex_to_rgb(hex_color):
    hex_color = hex_color.lstrip("#")
    return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))

def calcular_carga_modalidades(df_esc):
    if df_esc is None or df_esc.empty:
        return pd.DataFrame(), pd.DataFrame()
    df_calc = df_esc.copy()
    def dur_min(row):
        try:
            diff = time_to_min(str(row["Fim"])) - time_to_min(str(row["Inicio"]))
            if diff > 0:
                return diff
        except Exception:
            pass
        return 100 if str(row.get("Duracao", "")) == "1h40" else 50
    df_calc["Minutos_Turma"] = df_calc.apply(dur_min, axis=1)
    df_calc["Horas_Turma"] = (df_calc["Minutos_Turma"] / 60.0).round(2)
    resumo = (
        df_calc.groupby("Modalidade", as_index=False)
        .agg(
            Turmas=("Codigo", "count"),
            Total_Vagas=("Vagas", "sum"),
            Minutos_Semanais=("Minutos_Turma", "sum"),
            Horas_Semanais=("Horas_Turma", "sum"),
        )
    )
    resumo["Horas_Semanais"] = resumo["Horas_Semanais"].round(2)
    return df_calc, resumo

def normalizar_nome_docente(nome):
    return " ".join("".join(c for c in unicodedata.normalize("NFKD",str(nome).casefold()) if not unicodedata.combining(c)).split())

def sugerir_docentes(nomes, cadastro):
    cadastro = sorted(set(cadastro))
    linhas = []
    for nome in sorted(set(nomes)):
        if nome in cadastro:
            continue
        n = normalizar_nome_docente(nome)
        exatos = [p for p in cadastro if normalizar_nome_docente(p)==n]
        prefixos = [p for p in cadastro if normalizar_nome_docente(p).startswith(n+" ") or n.startswith(normalizar_nome_docente(p)+" ")]
        similares = sorted(((SequenceMatcher(None,n,normalizar_nome_docente(p)).ratio(),p) for p in cadastro),reverse=True)
        candidatos = exatos or prefixos or [p for score,p in similares if score>=0.76][:3]
        criterio = "Acentuação ou caixa" if exatos else "Nome parcial" if prefixos else "Semelhança textual" if candidatos else "Sem sugestão"
        linhas.append({"Nome histórico":nome,"Sugestões":" | ".join(candidatos),"Critério":criterio,"Situação":"Conferência necessária"})
    return pd.DataFrame(linhas,columns=["Nome histórico","Sugestões","Critério","Situação"])

def aplicar_conciliacao_grade(df, mapa):
    previa = df.copy()
    if previa.empty:
        return previa
    def docente_previa(r):
        chave = "disciplina_turno:"+str(r["Disciplina"]).strip()+"|"+str(r["Turno"]).strip()
        chave_segmento = chave+"|"+str(r["Segmento"]).strip()
        if chave_segmento in mapa:
            return mapa[chave_segmento]["destino"]
        if chave in mapa:
            return mapa[chave]["destino"]
        return " / ".join(mapa.get(n.strip(),{}).get("destino",n.strip()) for n in str(r["Professor"]).split("/"))
    previa["Professor"] = previa.apply(docente_previa,axis=1)
    return previa

def diagnosticar_grade(df):
    registros = []
    grupos = {}
    alertas = []
    for i,r in enumerate(df.to_dict("records")):
        try:
            ini,fim = str(r["Horario"]).split(" - ",1)
            if not all(re.fullmatch(r"(?:[01]\\d|2[0-3]):[0-5]\\d",v.strip()) for v in (ini,fim)):
                raise ValueError("Formato inválido")
            a,b = time_to_min(ini.strip()),time_to_min(fim.strip())
            if b<=a or r["Dia"] not in DIAS_SEMANA:
                raise ValueError("Dia ou intervalo inválido")
        except (ValueError,TypeError,KeyError):
            alertas.append({"Tipo":"Dado inválido","Recurso":str(r.get("Turma","")),"Dia":str(r.get("Dia","")),"Horário A":str(r.get("Horario","")),"Turma A":str(r.get("Turma","")),"Disciplina A":str(r.get("Disciplina","")),"Horário B":"","Turma B":"","Disciplina B":"","Situação":"Conferir horário"})
            continue
        recursos = [("Turma",r.get("Turma")),("Sala",r.get("Sala"))]
        prof = r.get("Professor")
        recursos += [("Docente",n.strip()) for n in str(prof).split("/") if pd.notna(prof)]
        for tipo,rec in set(recursos):
            if pd.isna(rec) or not str(rec).strip():
                continue
            chave = (tipo,str(rec).strip(),r["Dia"])
            grupos.setdefault(chave,[]).append((a,b,i,r))
    for (tipo,rec,dia),itens in grupos.items():
        itens.sort(key=lambda x:(x[0],x[1],x[2]))
        for i,(a,b,_,r) in enumerate(itens):
            for c,d,_,q in itens[i+1:]:
                if c>=b:
                    break
                if not intervals_overlap(a,b,c,d):
                    continue
                compartilhado = tipo=="Docente" and a==c and b==d and r["Professor"]==q["Professor"] and r["Disciplina"]==q["Disciplina"] and r["Turma"]!=q["Turma"]
                registros.append({"Tipo":tipo,"Recurso":rec,"Dia":dia,"Horário A":r["Horario"],"Turma A":r["Turma"],"Disciplina A":r["Disciplina"],"Horário B":q["Horario"],"Turma B":q["Turma"],"Disciplina B":q["Disciplina"],"Situação":"Possível compartilhamento" if compartilhado else "Conferir sobreposição"})
    return pd.DataFrame(registros+alertas,columns=["Tipo","Recurso","Dia","Horário A","Turma A","Disciplina A","Horário B","Turma B","Disciplina B","Situação"])

def gerar_excel_bytes(sheets_dict):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        for sheet_name, df in sheets_dict.items():
            safe_name = sheet_name[:31] if sheet_name else "Dados"
            if df is None or df.empty:
                pd.DataFrame({"Aviso": ["Sem registros"]}).to_excel(writer, sheet_name=safe_name, index=False)
            else:
                df.to_excel(writer, sheet_name=safe_name, index=False)
    output.seek(0)
    return output.getvalue()

class PDFRelatorioGeral(FPDF):
    def __init__(self, brand_cfg, titulo_rel):
        super().__init__(orientation="L", unit="mm", format="A4")
        self.brand = brand_cfg
        self.titulo_rel = titulo_rel
        self.c_prim = hex_to_rgb(brand_cfg["cor_primaria"])
        self.c_dest = hex_to_rgb(brand_cfg["cor_destaque"])

    def header(self):
        self.set_fill_color(*self.c_prim)
        self.rect(10, 8, 277, 14, style="F")
        self.set_fill_color(*self.c_dest)
        self.rect(10, 22, 277, 1.5, style="F")
        self.set_xy(14, 11)
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 10)
        self.cell(0, 6, f"{self.brand['escola_nome']} - {self.titulo_rel}", ln=True)
        self.ln(4)

def gerar_pdf_tabela_bytes(titulo_rel, df):
    pdf = PDFRelatorioGeral(identidade_efetiva(st.session_state.brand), titulo_rel)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(230, 230, 230)
    pdf.set_text_color(20, 20, 20)
    if df is None or df.empty:
        pdf.cell(0, 8, "Nenhum registro disponivel para exportacao.", border=1)
        return bytes(pdf.output())
    cols = list(df.columns)
    col_w = 277.0 / max(len(cols), 1)
    for c in cols:
        pdf.cell(col_w, 7, str(c)[:24], border=1, align="C", fill=True)
    pdf.ln()
    pdf.set_font("Helvetica", "", 7.5)
    for _, row in df.iterrows():
        for c in cols:
            val = str(row[c]) if pd.notna(row[c]) else ""
            pdf.cell(col_w, 6, val[:26], border=1, align="C")
        pdf.ln()
    return bytes(pdf.output())

init_session_state()
carregar_de_disco_se_existir()

# ==============================================================================
# 2. ESTILO CSS WHITE LABEL DINÂMICO
# ==============================================================================
def identidade_efetiva(cfg):
    resultado = dict(cfg)
    if not cfg.get("usar_paleta", True):
        resultado.update(cor_primaria="#183451", cor_secundaria="#235C70", cor_destaque="#E9B949")
    return resultado

b = identidade_efetiva(st.session_state.brand)
st.markdown(f"""
<style>
    .header-box {{
        background: linear-gradient(90deg, {b['cor_primaria']} 0%, {b['cor_secundaria']} 100%);
        padding: 18px 24px;
        border-radius: 10px;
        color: white;
        border-bottom: 5px solid {b['cor_destaque']};
        margin-bottom: 20px;
    }}
    .header-box h1 {{
        margin: 0;
        font-size: 1.65rem;
        font-weight: 700;
        color: #FFFFFF;
    }}
    .header-box p {{
        margin: 4px 0 0 0;
        font-size: 0.95rem;
        color: #FFF8E7;
    }}
    .badge-destaque {{
        background-color: {b['cor_destaque']};
        color: #111111;
        padding: 3px 10px;
        border-radius: 12px;
        font-weight: 700;
        font-size: 0.8rem;
    }}
    .stButton>button {{
        border-radius: 6px;
        font-weight: 600;
    }}
</style>
""", unsafe_allow_html=True)

# ==============================================================================
# 3. FUNÇÕES DE VALIDAÇÃO (RELÓGIO ÚNICO) E MOTOR OR-TOOLS
# ==============================================================================
def limites_diarios_turma(row_turma):
    seg=row_turma["Segmento"]
    tempos=horarios_configurados()[seg]
    regras=st.session_state.regras
    politica=regras.get("distribuicao_diaria",{}).get(seg)
    limites={}
    if politica is not None:
        for dia in DIAS_SEMANA:
            l=politica.get(dia,{})
            minimo,maximo=l.get("minimo"),l.get("maximo")
            if type(minimo) is not int or type(maximo) is not int or not 0<=minimo<=maximo<=len(tempos):
                raise ValueError("Limites diários inválidos: "+str(seg)+" / "+dia)
            if regras.get("bloquear_extensao",False) and row_turma["Turno"]=="Tarde" and dia in ("Segunda","Sexta"):
                maximo=min(maximo,5)
                if minimo>maximo:
                    raise ValueError("Limite mínimo incompatível com bloqueio de extensão: "+dia)
            limites[dia]=(minimo,maximo)
    else:
        dias_6={d.strip() for d in str(row_turma.get("Dias_6_Aula","")).split(",") if d.strip()}
        for dia in DIAS_SEMANA:
            n=sum(t["aula"]!="6ª Aula" or dia in dias_6 for t in tempos)
            limites[dia]=(n,n)
    return limites

def obter_slots_ativos_turma(row_turma):
    """Retorna todos os slots (Dia, Aula, Inicio, Fim, Min_Ini, Min_Fim) válidos da turma."""
    seg = row_turma["Segmento"]
    limites=limites_diarios_turma(row_turma)
    slots = []
    for dia in DIAS_SEMANA:
        minimo,maximo=limites[dia]
        for pos,s in enumerate(horarios_configurados()[seg][:maximo],1):
            slots.append({
                "Turma": row_turma["Turma"],
                "Sala": row_turma["Sala"],
                "Segmento": seg,
                "Turno": row_turma["Turno"],
                "Dia": dia,
                "Aula": s["aula"],
                "Inicio": s["inicio"],
                "Fim": s["fim"],
                "Min_Ini": time_to_min(s["inicio"]),
                "Min_Fim": time_to_min(s["fim"]),
                "Obrigatorio":pos<=minimo,
            })
    return slots

def validar_conflitos_plantoes(df_plantoes):
    """Regra de Ouro: Dois plantões que atendam a mesma série nunca no mesmo dia/horário."""
    conflitos = []
    rows = df_plantoes.to_dict("records")
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            p1, p2 = rows[i], rows[j]
            if p1["Dia"] != p2["Dia"]:
                continue
            s1, e1 = time_to_min(p1["Inicio"]), time_to_min(p1["Fim"])
            s2, e2 = time_to_min(p2["Inicio"]), time_to_min(p2["Fim"])
            if intervals_overlap(s1, e1, s2, e2):
                if p1["Professor"] == p2["Professor"]:
                    conflitos.append(
                        f"Choque de Professor ({p1['Professor']}) na {p1['Dia']}: "
                        f"{p1['Disciplina']} ({p1['Inicio']}-{p1['Fim']}) x {p2['Disciplina']} ({p2['Inicio']}-{p2['Fim']})."
                    )
                series1 = {s.strip() for s in str(p1["Series_Atendidas"]).split(",") if s.strip()}
                series2 = {s.strip() for s in str(p2["Series_Atendidas"]).split(",") if s.strip()}
                intersec = series1.intersection(series2)
                if intersec:
                    conflitos.append(
                        f"Choque de Série ({', '.join(intersec)}) na {p1['Dia']}: "
                        f"Plantão de {p1['Disciplina']} ({p1['Inicio']}-{p1['Fim']}) colide com {p2['Disciplina']} ({p2['Inicio']}-{p2['Fim']})."
                    )
    return conflitos

def calcular_carga_total_professores():
    """Soma aulas regulares + plantões + escolinhas (em blocos de 50min equivalentes)."""
    profs = st.session_state.professores_df["Professor"].tolist()
    resumo = {p: {"Regular": 0, "Compartilhadas": 0, "Plantoes": 0, "Escolinhas": 0} for p in profs}

    for _, r in st.session_state.matriz_df.iterrows():
        p = r["Professor"]
        nomes = [n.strip() for n in str(p).split("/")]
        for nome in set(nomes):
            if nome in resumo:
                resumo[nome]["Compartilhadas" if len(nomes)>1 else "Regular"] += int(r["Aulas_Semana"])

    for _, r in st.session_state.plantoes_publicados_df.iterrows():
        p = r["Professor"]
        if p in resumo:
            resumo[p]["Plantoes"] += 1

    for _, r in st.session_state.escolinhas_publicadas_df.iterrows():
        p = r["Professor"]
        if p in resumo:
            qtd = 2 if r["Duracao"] == "1h40" else 1
            resumo[p]["Escolinhas"] += qtd

    lista = []
    for p, vals in resumo.items():
        total = vals["Regular"] + vals["Plantoes"] + vals["Escolinhas"]
        lista.append({
            "Professor": p,
            "Aulas Regulares (individuais)": vals["Regular"],
            "Vínculos compartilhados (turma-tempos)": vals["Compartilhadas"],
            "Plantões": vals["Plantoes"],
            "Escolinhas (tempos)": vals["Escolinhas"],
            "Carga Parcial (sem compartilhadas)": total
        })
    return pd.DataFrame(lista)

def nomes_docentes(valor):
    return tuple(sorted(set(n.strip() for n in str(valor).split("/") if n.strip())))

def consolidar_distribuicao(matriz,turmas):
    if turmas["Turma"].duplicated().any():
        raise ValueError("Há turmas duplicadas no cadastro.")
    detalhe = matriz.reset_index(drop=True).copy()
    detalhe["_vinculo"] = detalhe.index
    detalhe = detalhe.merge(turmas[["Turma","Serie","Segmento","Turno"]],on="Turma",how="left",validate="many_to_one")
    if detalhe[["Serie","Segmento","Turno"]].isna().any().any():
        raise ValueError("Há vínculos sem turma ou série cadastrada.")
    return detalhe[["_vinculo","Serie","Segmento","Turno","Turma","Disciplina","Professor","Aulas_Semana"]]

def resumir_distribuicao(detalhe):
    colunas = ["Serie","Turno","Disciplina","Professor","Turmas","Aulas por turma","Turma-tempos"]
    registros = []
    for (serie,turno,disc,prof),g in detalhe.groupby(["Serie","Turno","Disciplina","Professor"],sort=True,dropna=False):
        q = g.groupby("Turma")["Aulas_Semana"].sum()
        registros.append({"Serie":serie,"Turno":turno,"Disciplina":disc,"Professor":prof,"Turmas":", ".join(map(str,q.index)),"Aulas por turma":", ".join(str(t)+": "+str(int(v)) for t,v in q.items()),"Turma-tempos":int(q.sum())})
    return pd.DataFrame(registros,columns=colunas)

def substituir_docente_vinculos(matriz,grupos,fixas,turmas,professores,indices,origem,destino,intervalo):
    """Troca pontual; propaga apenas grupos tocados e suas fixações, sem mudar carga."""
    m = matriz.reset_index(drop=True).copy()
    g = grupos.copy()
    f = fixas.copy()
    if origem==destino or origem not in set(professores["Professor"]) or destino not in set(professores["Professor"]):
        raise ValueError("Escolha dois docentes distintos e cadastrados.")
    slots = {r["Turma"]:obter_slots_ativos_turma(r) for _,r in turmas.iterrows()}
    gl,gc = validar_grupos_compartilhados(m,g,slots)
    alvos = set(indices)
    if not alvos or not alvos.issubset(set(m.index)):
        raise ValueError("Selecione vínculos curriculares válidos.")
    grupos_alvo = set()
    for i in list(alvos):
        if origem not in nomes_docentes(m.loc[i,"Professor"]):
            raise ValueError("O docente de origem não pertence a todos os vínculos selecionados.")
        if i in gl:
            grupos_alvo.add(gl[i])
            alvos.update(gc[gl[i]][0])
    cadastro = professores.set_index("Professor")
    if not cadastro.index.is_unique:
        raise ValueError("Existem professores duplicados.")
    mudancas = []
    def trocar(valor):
        nomes = [n.strip() for n in str(valor).split("/")]
        if destino in nomes:
            raise ValueError("O novo professor já integra este agrupamento.")
        return " / ".join(destino if n==origem else n for n in nomes)
    for i in sorted(alvos):
        r = m.loc[i]
        turno = turmas.loc[turmas["Turma"]==r["Turma"],"Turno"].iloc[0]
        if bool(cadastro.loc[destino,"Bloqueio_Manha" if turno=="Manhã" else "Bloqueio_Tarde"]):
            raise ValueError("O novo docente tem bloqueio no turno de "+str(r["Turma"]))
        antes = r["Professor"]
        depois = trocar(antes)
        mask = (f["Turma"]==r["Turma"]) & (f["Disciplina"]==r["Disciplina"]) & f["Professor"].map(lambda v:nomes_docentes(v)==nomes_docentes(antes))
        f.loc[mask,"Professor"] = depois
        m.loc[i,"Professor"] = depois
        mudancas.append({"Turma":r["Turma"],"Disciplina":r["Disciplina"],"Professor anterior":antes,"Novo professor":depois,"Aulas_Semana":r["Aulas_Semana"],"Grupo":gl.get(i,""),"Fixações transferidas":int(mask.sum())})
    for idx,r in g.iterrows():
        if r["Grupo"] in grupos_alvo:
            g.loc[idx,"Professor"] = trocar(r["Professor"])
    chaves = [(r["Turma"],r["Disciplina"],nomes_docentes(r["Professor"])) for _,r in m.iterrows()]
    if len(chaves)!=len(set(chaves)):
        raise ValueError("A substituição criaria vínculos curriculares duplicados; ajuste a matriz primeiro.")
    gl2,gc2 = validar_grupos_compartilhados(m,g,slots)
    resolver_aulas_fixadas(f,m,slots,gl2,gc2,intervalo)
    return m,g,f,pd.DataFrame(mudancas)

def validar_grupos_compartilhados(matriz, grupos, slots_por_turma):
    # Um grupo possui uma linha curricular por turma. Cada encontro ocupa todos
    # os professores do grupo, sem multiplicar a carga pelo número de turmas.
    por_linha = {}
    configuracoes = {}
    compartilhadas = {i for i,r in matriz.iterrows() if len(nomes_docentes(r["Professor"]))>1}
    for _,g in grupos.iterrows():
        grupo = str(g["Grupo"]).strip()
        turmas = [t.strip() for t in str(g["Turmas"]).split("|") if t.strip()]
        profs = nomes_docentes(g["Professor"])
        try:
            qtd = int(g["Aulas_Semana"])
            if float(g["Aulas_Semana"]) != qtd or qtd<=0:
                raise ValueError()
        except (TypeError,ValueError,OverflowError):
            raise ValueError("Carga semanal inválida no grupo "+grupo)
        if not grupo or grupo in configuracoes or not turmas or len(turmas)!=len(set(turmas)) or len(profs)<2:
            raise ValueError("Identificação, turmas ou docentes inválidos no grupo "+grupo)
        indices = []
        for turma in turmas:
            linhas = [i for i,r in matriz.iterrows() if r["Turma"]==turma and r["Disciplina"]==g["Disciplina"] and nomes_docentes(r["Professor"])==profs]
            if len(linhas)!=1 or linhas[0] in por_linha or turma not in slots_por_turma:
                raise ValueError("Vínculo curricular ausente, duplicado ou ambíguo no grupo "+grupo+": "+turma)
            i = linhas[0]
            if int(matriz.loc[i,"Aulas_Semana"])!=qtd:
                raise ValueError("Carga incompatível no grupo "+grupo)
            indices.append(i)
            por_linha[i] = grupo
        conjuntos = [{(sl["Dia"],sl["Min_Ini"],sl["Min_Fim"]) for sl in slots_por_turma[t]} for t in turmas]
        comuns = set.intersection(*conjuntos)
        fixar = str(g.get("Fixar_Referencia",False)).strip().lower() in ("true","1","sim")
        if fixar:
            fixos = set()
            for item in str(g.get("Horarios_Referencia","")).split(";"):
                if not item.strip():
                    continue
                try:
                    dia,hor = item.strip().split("|",1)
                    ini,fim = hor.strip().split(" - ",1)
                    fixos.add((dia.strip(),time_to_min(ini.strip()),time_to_min(fim.strip())))
                except (ValueError,TypeError):
                    raise ValueError("Horário de referência inválido: "+grupo)
            if len(fixos)!=qtd or not fixos.issubset(comuns):
                raise ValueError("Horários fixados incompatíveis: "+grupo)
            comuns = fixos
        if len(comuns)<qtd:
            raise ValueError("Horários comuns insuficientes: "+grupo)
        configuracoes[grupo] = (indices,comuns)
    if set(por_linha)!=compartilhadas:
        raise ValueError("Cadastre todos os vínculos com múltiplos docentes em Aulas compartilhadas.")
    return por_linha,configuracoes

def resolver_aulas_fixadas(fixas,matriz,slots_por_turma,grupos_linha,grupos_cfg,intervalo=0):
    """Expande uma fixação de grupo para todas as turmas. Rejeita conflitos estruturais."""
    if not matriz.index.is_unique:
        raise ValueError("Índices curriculares duplicados.")
    resultado = set()
    for _,r in fixas.iterrows():
        if any(pd.isna(r[k]) or not str(r[k]).strip() for k in ("Turma","Disciplina","Professor","Dia","Horario")):
            raise ValueError("Preencha todos os campos da aula fixada.")
        linhas = [i for i,m in matriz.iterrows() if m["Turma"]==r["Turma"] and m["Disciplina"]==r["Disciplina"] and nomes_docentes(m["Professor"])==nomes_docentes(r["Professor"])]
        if len(linhas)!=1:
            raise ValueError("Vínculo curricular ausente ou ambíguo: "+str(r["Turma"])+" / "+str(r["Disciplina"]))
        i = linhas[0]
        try:
            a,b = str(r["Horario"]).split(" - ",1)
            tempo = (str(r["Dia"]).strip(),time_to_min(a.strip()),time_to_min(b.strip()))
        except (ValueError,TypeError):
            raise ValueError("Horário fixado inválido.")
        grupo = grupos_linha.get(i)
        if grupo is not None:
            indices,comuns = grupos_cfg[grupo]
            if tempo not in comuns:
                raise ValueError("Horário incompatível com o grupo "+grupo)
        else:
            indices = [i]
        for idx in indices:
            turma = matriz.loc[idx,"Turma"]
            candidatos = [j for j,sl in enumerate(slots_por_turma[turma]) if (sl["Dia"],sl["Min_Ini"],sl["Min_Fim"])==tempo]
            if len(candidatos)!=1:
                raise ValueError("Horário indisponível para "+str(turma))
            resultado.add((idx,candidatos[0]))
    # Inclui os grupos integralmente fixados na configuração, mesmo sem linhas manuais.
    for grupo,(indices,comuns) in grupos_cfg.items():
        if len(comuns)!=int(matriz.loc[indices[0],"Aulas_Semana"]):
            continue
        for idx in indices:
            turma = matriz.loc[idx,"Turma"]
            for j,sl in enumerate(slots_por_turma[turma]):
                if (sl["Dia"],sl["Min_Ini"],sl["Min_Fim"]) in comuns:
                    resultado.add((idx,j))
    for i in {i for i,j in resultado}:
        if sum(idx==i for idx,j in resultado)>int(matriz.loc[i,"Aulas_Semana"]):
            raise ValueError("Fixações excedem a carga semanal: "+str(matriz.loc[i,"Turma"])+" / "+str(matriz.loc[i,"Disciplina"]))
    ocupacoes = []
    for i,j in sorted(resultado):
        r = matriz.loc[i]
        sl = slots_por_turma[r["Turma"]][j]
        grupo = grupos_linha.get(i)
        profs = set(nomes_docentes(r["Professor"]))
        for outro,so,go,po in ocupacoes:
            if sl["Dia"]!=so["Dia"]:
                continue
            sobrepoe = intervals_overlap(sl["Min_Ini"],sl["Min_Fim"],so["Min_Ini"],so["Min_Fim"])
            mesmo_evento = grupo is not None and grupo==go and sl["Min_Ini"]==so["Min_Ini"] and sl["Min_Fim"]==so["Min_Fim"]
            if sobrepoe and (sl["Turma"]==so["Turma"] or sl["Sala"]==so["Sala"] or (profs & po and not mesmo_evento)):
                raise ValueError("Conflito entre fixações: "+str(sl["Turma"])+" / "+str(so["Turma"])+" em "+sl["Dia"])
            if profs & po and sl["Turno"]!=so["Turno"]:
                manha,tarde = (sl,so) if sl["Turno"]=="Manhã" else (so,sl)
                if tarde["Min_Ini"]-manha["Min_Fim"]<intervalo:
                    raise ValueError("Intervalo entre turnos insuficiente nas fixações.")
        ocupacoes.append((i,sl,grupo,profs))
    return resultado

def janelas_coordenacao(config,duracao,compromissos,professor):
    """Candidatos dentro dos turnos, nas fronteiras de aulas e compromissos."""
    if duracao<=0:
        return []
    saida = set()
    for turno in ("Manhã","Tarde"):
        if bool(professor["Bloqueio_Manha" if turno=="Manhã" else "Bloqueio_Tarde"]):
            continue
        tempos = [a for seg,aulas in config.items() if seg.endswith(turno) for a in aulas]
        if not tempos:
            continue
        limites = {time_to_min(a[k]) for a in tempos for k in ("inicio","fim")}
        primeiro,ultimo = min(limites),max(limites)
        for dia in DIAS_SEMANA:
            fixos = [(a,b) for d,a,b in compromissos if d==dia]
            fronteiras = limites | {t for a,b in fixos for t in (a,b)}
            inicios = fronteiras | {t-duracao for t in fronteiras}
            for ini in sorted(inicios):
                fim = ini+duracao
                if primeiro<=ini<fim<=ultimo and not any(intervals_overlap(ini,fim,a,b) for a,b in fixos):
                    saida.add((dia,turno,ini,fim))
    return sorted(saida,key=lambda x:(DIAS_SEMANA.index(x[0]),x[2],x[3],x[1]))

def conflito_coordenacao(slot,dia,turno,ini,fim,intervalo):
    if slot["Dia"]!=dia:
        return False
    if intervals_overlap(slot["Min_Ini"],slot["Min_Fim"],ini,fim):
        return True
    if slot["Turno"]==turno:
        return False
    if turno=="Manhã":
        return slot["Min_Ini"]-fim<intervalo
    return ini-slot["Min_Fim"]<intervalo

def chave_horario_grade(r):
    return (str(r["Turma"]).strip(),str(r["Dia"]).strip(),str(r["Horario"]).strip())

def assinatura_aula(r):
    return (str(r["Disciplina"]).strip(),nomes_docentes(r["Professor"]),str(r["Sala"]).strip())

def indexar_grade_comparacao(df):
    resultado = {}
    for r in df.to_dict("records"):
        chave = chave_horario_grade(r)
        if chave in resultado:
            raise ValueError("A grade de referência possui mais de uma aula no mesmo horário da turma.")
        resultado[chave] = assinatura_aula(r)
    return resultado

def comparar_grades(antes,depois):
    a,b = indexar_grade_comparacao(antes),indexar_grade_comparacao(depois)
    linhas = []
    for turma,dia,hor in sorted(set(a)|set(b),key=lambda k:(k[0],DIAS_SEMANA.index(k[1]) if k[1] in DIAS_SEMANA else 99,k[2])):
        x,y = a.get((turma,dia,hor)),b.get((turma,dia,hor))
        if x==y:
            continue
        tipo = "Novo horário" if x is None else "Horário removido" if y is None else "Disciplina alterada" if x[0]!=y[0] else "Professor ou sala alterados"
        linhas.append({"Turma":turma,"Dia":dia,"Horario":hor,"Disciplina antes":x[0] if x else "","Professor antes":" / ".join(x[1]) if x else "","Sala antes":x[2] if x else "","Disciplina depois":y[0] if y else "","Professor depois":" / ".join(y[1]) if y else "","Sala depois":y[2] if y else "","Tipo":tipo})
    return pd.DataFrame(linhas,columns=["Turma","Dia","Horario","Disciplina antes","Professor antes","Sala antes","Disciplina depois","Professor depois","Sala depois","Tipo"]),sum(a[k]==b[k] for k in set(a)&set(b))

def auditar_solucao(grade,coord_auto,matriz,turmas,professores,grupos,fixas,coord_fixa,compromissos,intervalo,exigido):
    """Validação independente da saída do solver antes de oferecer publicação."""
    erros = []
    if grade.empty:
        return ["Grade vazia."]
    slots = {r["Turma"]:obter_slots_ativos_turma(r) for _,r in turmas.iterrows()}
    def chave_slot(sl):
        return (sl["Turma"],sl["Dia"],sl["Inicio"]+" - "+sl["Fim"],str(sl["Sala"]))
    previstos = {chave_slot(sl) for lista in slots.values() for sl in lista}
    obrigatorios={chave_slot(sl) for lista in slots.values() for sl in lista if sl.get("Obrigatorio",True)}
    reais = [(r["Turma"],r["Dia"],r["Horario"],str(r["Sala"])) for r in grade.to_dict("records")]
    conjunto_reais=set(reais)
    if len(reais)!=len(conjunto_reais) or not obrigatorios.issubset(conjunto_reais) or not conjunto_reais.issubset(previstos):
        erros.append("Cobertura de horários, turmas ou salas diferente da configuração.")
    for turma,lista in slots.items():
        for dia in DIAS_SEMANA:
            ordem=[chave_slot(sl) in conjunto_reais for sl in lista if sl["Dia"]==dia]
            if any(not a and b for a,b in zip(ordem,ordem[1:])):
                erros.append("Janela entre aulas da turma: "+str(turma)+" / "+dia)
    from collections import Counter
    def vinculo(r):
        return (r["Turma"],r["Disciplina"],nomes_docentes(r["Professor"]))
    esperado = Counter()
    for r in matriz.to_dict("records"):
        esperado[vinculo(r)] += int(r["Aulas_Semana"])
    obtido = Counter(vinculo(r) for r in grade.to_dict("records"))
    if esperado!=obtido:
        erros.append("Carga curricular diferente da matriz.")
    if any(n>2 for n in Counter((r["Turma"],r["Dia"],r["Disciplina"]) for r in grade.to_dict("records")).values()):
        erros.append("Mais de dois tempos da mesma disciplina no dia.")
    gl,gc = validar_grupos_compartilhados(matriz,grupos,slots)
    indice = {vinculo(r):i for i,r in matriz.iterrows()}
    obrigatorias = resolver_aulas_fixadas(fixas,matriz,slots,gl,gc,intervalo)
    mapa_grade = {(r["Turma"],r["Dia"],r["Horario"]):vinculo(r) for r in grade.to_dict("records")}
    for i,j in obrigatorias:
        r = matriz.loc[i]
        sl = slots[r["Turma"]][j]
        if mapa_grade.get((r["Turma"],sl["Dia"],sl["Inicio"]+" - "+sl["Fim"]))!=vinculo(r):
            erros.append("Fixação não preservada: "+str(r["Turma"]))
    eventos_grupos = {}
    aulas = {p:set() for p in professores.index}
    salas = {}
    for r in grade.to_dict("records"):
        a,b=map(time_to_min,r["Horario"].split(" - "))
        i=indice.get(vinculo(r))
        g=gl.get(i)
        evento = (r["Dia"],a,b,r["Turno"],g if g is not None else r["Turma"],r["Disciplina"])
        if g is not None:
            eventos_grupos.setdefault((g,r["Dia"],a,b),set()).add(r["Turma"])
        salas.setdefault((r["Sala"],r["Dia"]),[]).append((a,b,r["Turma"]))
        for p in nomes_docentes(r["Professor"]):
            if p not in aulas:
                erros.append("Professor ausente do cadastro: "+p)
                continue
            if bool(professores.loc[p,"Bloqueio_Manha" if r["Turno"]=="Manhã" else "Bloqueio_Tarde"]):
                erros.append("Bloqueio de turno desrespeitado: "+p)
            aulas[p].add(evento)
    for (g,d,a,b),ts in eventos_grupos.items():
        indices,comuns=gc[g]
        if ts!={matriz.loc[i,"Turma"] for i in indices} or (d,a,b) not in comuns:
            erros.append("Grupo compartilhado dessincronizado: "+g)
    for (s,d),lista in salas.items():
        if any(intervals_overlap(a,b,c,f) for j,(a,b,t) in enumerate(lista) for c,f,u in lista[j+1:]):
            erros.append("Choque de sala: "+str(s)+" / "+d)
    for p,lista in aulas.items():
        lista = sorted(lista)
        contagem = Counter(d for d,a,b,t,g,disc in lista)
        if any(n>int(professores.loc[p,"Max_Aulas_Dia"]) for n in contagem.values()):
            erros.append("Limite diário desrespeitado: "+p)
        for j,(d,a,b,t,g,disc) in enumerate(lista):
            if any(dd==d and intervals_overlap(a,b,c,f) for dd,c,f in compromissos[p]):
                erros.append("Choque com compromisso fixo: "+p+" / "+d)
            for dd,c,f,tt,gg,discc in lista[j+1:]:
                if d!=dd:
                    continue
                if intervals_overlap(a,b,c,f):
                    erros.append("Choque docente: "+p+" / "+d)
                elif t!=tt:
                    if (c-b if t=="Manhã" else a-f)<intervalo:
                        erros.append("Intervalo entre turnos insuficiente: "+p+" / "+d)
    for p,lista in aulas.items():
        if not lista:
            continue
        fixados = coord_fixa[p]
        autos = []
        for r in coord_auto[coord_auto["Professor"]==p].to_dict("records"):
            a,b=time_to_min(r["Inicio"]),time_to_min(r["Fim"])
            turnos = [t for t in ("Manhã","Tarde") if any(seg.endswith(t) and min(time_to_min(x["inicio"]) for x in cfg)<=a<b<=max(time_to_min(x["fim"]) for x in cfg) for seg,cfg in horarios_configurados().items())]
            if len(turnos)!=1 or b-a!=exigido or bool(professores.loc[p,"Bloqueio_Manha" if turnos[0]=="Manhã" else "Bloqueio_Tarde"]):
                erros.append("Coordenação automática inválida: "+p)
                continue
            autos.append((r["Dia"],turnos[0],a,b))
            if any(d==r["Dia"] and intervals_overlap(a,b,c,f) for d,c,f in compromissos[p]):
                erros.append("Coordenação em choque com compromisso fixo: "+p)
        if exigido and max([b-a for d,t,a,b in fixados+autos],default=0)<exigido:
            erros.append("Coordenação semanal insuficiente: "+p)
        for d,t,a,b in fixados+autos:
            for dd,c,f,tt,g,disc in lista:
                sl={"Dia":dd,"Turno":tt,"Min_Ini":c,"Min_Fim":f}
                if conflito_coordenacao(sl,d,t,a,b,intervalo):
                    erros.append("Coordenação em conflito com aula ou intervalo: "+p)
    return sorted(set(erros))

def texto_celula(v):
    return "" if pd.isna(v) else str(v).strip()

def booleano_celula(v):
    return texto_celula(v).lower() in ("true","1","sim","yes")

def ler_intervalo(inicio,fim):
    a,b = texto_celula(inicio),texto_celula(fim)
    if not all(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",v) for v in (a,b)):
        raise ValueError("Use horários no formato HH:MM.")
    a,b=time_to_min(a),time_to_min(b)
    if a>=b:
        raise ValueError("O horário final deve ser posterior ao inicial.")
    return a,b

def margem_minutos(v):
    if not texto_celula(v):
        return 0
    x=float(v)
    if not 0<=x<=240 or x!=int(x):
        raise ValueError("A margem de deslocamento deve ser um inteiro entre 0 e 240 minutos.")
    return int(x)

def compromissos_cadastrados(df,cadastro,fonte,externos=False):
    eventos=[]
    pendentes=0
    for _,r in df.iterrows():
        p=texto_celula(r.get("Professor"))
        if not p:
            pendentes+=1
            continue
        if p not in cadastro:
            raise ValueError(f"{fonte}: docente não cadastrado ({p}).")
        a,b=ler_intervalo(r.get("Inicio"),r.get("Fim"))
        dias=[x.strip() for x in texto_celula(r.get("Dia")).split(",")]
        if not dias or any(d not in DIAS_SEMANA for d in dias):
            raise ValueError(f"{fonte}: dia inválido para {p}.")
        antes=margem_minutos(r.get("Margem_Antes_Min"))
        depois=margem_minutos(r.get("Margem_Depois_Min"))
        unidade=texto_celula(r.get("Unidade"))
        if externos and not unidade:
            raise ValueError("Informe a unidade de cada compromisso externo.")
        for d in sorted(set(dias)):
            eventos.append((p,d,max(0,a-antes),min(1440,b+depois)))
    return eventos,pendentes

def fixacoes_da_protecao(protegida,turmas,slots):
    if protegida.empty:
        return pd.DataFrame(columns=SCHEMAS["aulas_fixadas_df"])
    chaves=["Turma","Dia","Horario"]
    if protegida.duplicated(chaves).any():
        raise ValueError("Proteção de grade contém horários duplicados.")
    existentes = {r["Turma"]:r for _,r in turmas.iterrows()}
    for _,r in protegida.iterrows():
        if r["Turma"] not in existentes:
            raise ValueError("Turma protegida deixou de existir: "+str(r["Turma"]))
        correspondentes=[sl for sl in slots[r["Turma"]] if sl["Dia"]==r["Dia"] and sl["Inicio"]+" - "+sl["Fim"]==r["Horario"]]
        if len(correspondentes)!=1:
            raise ValueError("Horário protegido não existe mais: "+str(r["Turma"]))
        sl=correspondentes[0]
        if any(str(sl[c])!=str(r[c]) for c in ("Sala","Segmento","Turno","Aula")):
            raise ValueError("Configuração de turma/tempo alterada em aula protegida: "+str(r["Turma"]))
    return protegida[SCHEMAS["aulas_fixadas_df"]].copy()

def conferir_protecao(grade,protegida):
    if protegida.empty:
        return True
    cols=SCHEMAS["grade_gerada_df"]
    atual=grade[cols].astype(str)
    antiga=protegida[cols].astype(str)
    return set(map(tuple,antiga.to_numpy())).issubset(set(map(tuple,atual.to_numpy())))

def turno_intervalo(a,b):
    for turno in ("Manhã","Tarde"):
        tempos=[x for seg,cfg in horarios_configurados().items() if seg.endswith(turno) for x in cfg]
        if tempos and min(time_to_min(x["inicio"]) for x in tempos)<=a<b<=max(time_to_min(x["fim"]) for x in tempos):
            return turno
    return ""

def atividade_evento(r,tipo,professores,turmas):
    p=texto_celula(r.get("Professor"))
    if not p or p not in professores.index:
        raise ValueError(tipo+": professor pendente ou não cadastrado ("+p+").")
    d=texto_celula(r.get("Dia"))
    if d not in DIAS_SEMANA:
        raise ValueError(tipo+": dia inválido para "+p)
    a,b=ler_intervalo(r.get("Inicio"),r.get("Fim"))
    turno=turno_intervalo(a,b)
    sala=texto_celula(r.get("Sala"))
    unidade=texto_celula(r.get("Unidade"))
    origem=texto_celula(r.get("Turno_Origem"))
    series={x.strip() for x in texto_celula(r.get("Series_Atendidas")).split(",") if x.strip()}
    if tipo=="Acompanhamento":
        if origem not in ("Manhã","Tarde") or turno not in ("Manhã","Tarde") or origem==turno:
            raise ValueError("Acompanhamento deve ocorrer no contraturno: "+p)
        if b-a!=50:
            raise ValueError("Acompanhamento deve ter 50 minutos: "+p)
        if not series or not series.issubset(set(turmas.loc[turmas["Turno"]==origem,"Serie"])):
            raise ValueError("Séries ou turno de origem incompatíveis no acompanhamento de "+p)
        if not sala:
            raise ValueError("Informe a sala do acompanhamento de "+p)
        unidade="Grade regular"
    elif tipo=="Escolinha":
        if not unidade or not texto_celula(r.get("Codigo")) or not texto_celula(r.get("Modalidade")):
            raise ValueError("Escolinha exige código, modalidade e unidade.")
        duracao=texto_celula(r.get("Duracao"))
        if duracao in ("50 min","1h40") and b-a!=(50 if duracao=="50 min" else 100):
            raise ValueError("Duração incompatível na escolinha "+texto_celula(r.get("Codigo")))
    elif tipo=="Outra unidade" and not unidade:
        raise ValueError("Informe a unidade do compromisso externo.")
    elif tipo=="Coordenação":
        unidade="Grade regular"
    if tipo!="Outra unidade" and turno and booleano_celula(professores.loc[p,"Bloqueio_Manha" if turno=="Manhã" else "Bloqueio_Tarde"]):
        raise ValueError(tipo+": professor bloqueado no turno ("+p+").")
    antes=margem_minutos(r.get("Margem_Antes_Min"))
    depois=margem_minutos(r.get("Margem_Depois_Min"))
    sala_chave=("Grade regular",sala) if sala and (tipo=="Acompanhamento" or booleano_celula(r.get("Sala_Regular"))) else ((unidade,sala) if sala else None)
    return {"tipo":tipo,"professores":{p},"dia":d,"a":a,"b":b,"turno":turno,"unidade":unidade,"sala":sala_chave,"publico":{(origem,x) for x in series} if tipo=="Acompanhamento" else set(),"antes":antes,"depois":depois,"rotulo":texto_celula(r.get("Codigo")) or texto_celula(r.get("Disciplina")) or texto_celula(r.get("Atividade")) or tipo}

def eventos_regulares(grade):
    saida=[]
    for r in grade.to_dict("records"):
        a,b=ler_intervalo(*str(r["Horario"]).split(" - ",1))
        saida.append({"tipo":"Regular","professores":set(nomes_docentes(r["Professor"])),"dia":r["Dia"],"a":a,"b":b,"turno":r["Turno"],"unidade":"Grade regular","sala":("Grade regular",str(r["Sala"])),"publico":set(),"antes":0,"depois":0,"rotulo":str(r["Turma"])+" "+str(r["Disciplina"])})
    return saida

def eventos_compartilhados_integracao(grade,coord,ap,esc,externos,professores,turmas):
    eventos=eventos_regulares(grade)
    erros=[]
    for tipo,df in (("Coordenação",coord),("Acompanhamento",ap),("Escolinha",esc),("Outra unidade",externos)):
        for j,r in enumerate(df.to_dict("records"),1):
            for dia in [d.strip() for d in texto_celula(r.get("Dia")).split(",")]:
                try:
                    eventos.append(atividade_evento(dict(r,Dia=dia),tipo,professores,turmas))
                except (ValueError,TypeError,KeyError) as e:
                    erros.append({"Modulo A":tipo,"Modulo B":"","Dia":dia,"Recurso":"Cadastro","Evento A":str(j),"Evento B":"","Problema":str(e)})
    return eventos,erros

def conflito_eventos(e,f,intervalo):
    if e["dia"]!=f["dia"]:
        return []
    conflitos=[]
    sobrepoe=intervals_overlap(e["a"],e["b"],f["a"],f["b"])
    comuns=e["professores"] & f["professores"]
    if comuns:
        if sobrepoe:
            conflitos.append(("Docente: "+", ".join(sorted(comuns)),"Sobreposição de atividades"))
        else:
            primeiro,segundo=(e,f) if e["a"]<=f["a"] else (f,e)
            lacuna=segundo["a"]-primeiro["b"]
            if primeiro["turno"]=="Manhã" and segundo["turno"]=="Tarde" and lacuna<intervalo:
                conflitos.append(("Docente: "+", ".join(sorted(comuns)),"Intervalo entre turnos insuficiente"))
            if primeiro["unidade"]!=segundo["unidade"] and lacuna<max(primeiro["depois"],segundo["antes"]):
                conflitos.append(("Docente: "+", ".join(sorted(comuns)),"Margem de deslocamento insuficiente"))
    if sobrepoe and e["sala"] is not None and e["sala"]==f["sala"]:
        conflitos.append(("Sala: "+str(e["sala"][1]),"Sobreposição de sala"))
    publicos=e["publico"] & f["publico"]
    if sobrepoe and publicos:
        conflitos.append(("Público: "+", ".join(x+" "+t for t,x in sorted(publicos)),"Atendimentos simultâneos para a mesma série e turno de origem"))
    return conflitos

def validar_disponibilidade_substituicoes(df,profs):
    saida=[]
    cadastrados=set(profs["Professor"])
    for i,r in enumerate(df.to_dict("records"),1):
        p=texto_celula(r.get("Professor"))
        d=texto_celula(r.get("Dia"))
        if p not in cadastrados or d not in DIAS_SEMANA:
            raise ValueError(f"Linha {i}: informe professor cadastrado e dia válido.")
        ler_intervalo(r.get("Inicio"),r.get("Fim"))
        ini=texto_celula(r.get("Valido_De"))
        fim=texto_celula(r.get("Valido_Ate"))
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",ini) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",fim):
            raise ValueError(f"Linha {i}: informe validade inicial e final em AAAA-MM-DD.")
        a,b=pd.Timestamp(ini),pd.Timestamp(fim)
        if a>b:
            raise ValueError(f"Linha {i}: validade final anterior à inicial.")
        saida.append({k:texto_celula(r.get(k)) for k in SCHEMAS["disponibilidade_substituicoes_df"]})
    return pd.DataFrame(saida,columns=SCHEMAS["disponibilidade_substituicoes_df"]).drop_duplicates().reset_index(drop=True)

def candidatos_substituicao(data,aula,grade,profs,matriz,disponiveis,registros,eventos,bloqueios,intervalo):
    data=pd.Timestamp(data).normalize()
    if data.weekday()>=5 or aula["Dia"]!=DIAS_SEMANA[data.weekday()]:
        raise ValueError("A data não corresponde ao dia da aula.")
    a,b=ler_intervalo(*str(aula["Horario"]).split(" - ",1))
    if len(nomes_docentes(aula["Professor"]))!=1:
        raise ValueError("Aulas compartilhadas precisam de tratamento conjunto; não são substituídas por este módulo.")
    titular=nomes_docentes(aula["Professor"])[0]
    if grade.empty or len(grade[(grade.Turma==aula["Turma"])&(grade.Dia==aula["Dia"])&(grade.Horario==aula["Horario"])])!=1:
        raise ValueError("Aula não identificada na grade oficial.")
    ativos=[r for r in registros.to_dict("records") if texto_celula(r.get("Data"))==data.date().isoformat() and r.get("Status") in ("Confirmada","Realizada")]
    if any(r["Turma"]==aula["Turma"] and intervals_overlap(a,b,*ler_intervalo(*str(r["Horario"]).split(" - ",1))) for r in ativos):
        raise ValueError("Já existe substituição ativa para esta turma nesse horário.")
    janelas=validar_disponibilidade_substituicoes(disponiveis,profs)
    elegiveis=[]
    for p in sorted(set(janelas["Professor"])):
        if p==titular:
            continue
        j=janelas[(janelas.Professor==p)&(janelas.Dia==aula["Dia"])]
        if not any(pd.Timestamp(r["Valido_De"])<=data<=pd.Timestamp(r["Valido_Ate"]) and (lambda x,y:x<=a<b<=y)(*ler_intervalo(r["Inicio"],r["Fim"])) for r in j.to_dict("records")):
            continue
        pr=profs[profs.Professor==p].iloc[0]
        if booleano_celula(pr["Bloqueio_Manha" if aula["Turno"]=="Manhã" else "Bloqueio_Tarde"]):
            continue
        if any(r["Professor"]==p and r["Dia"]==aula["Dia"] and intervals_overlap(a,b,*ler_intervalo(r["Inicio"],r["Fim"])) for r in bloqueios.to_dict("records")):
            continue
        evento={"tipo":"Substituição","professores":{p},"dia":aula["Dia"],"a":a,"b":b,"turno":aula["Turno"],"unidade":"Grade regular","sala":None,"publico":set(),"antes":0,"depois":0,"rotulo":"Substituição"}
        ocup=[e for e in eventos if e["dia"]==aula["Dia"] and p in e["professores"]]
        if any(conflito_eventos(evento,e,intervalo) for e in ocup):
            continue
        extras=[]
        indisponivel=False
        for r in ativos:
            if p not in (r["Substituto"],r["Titular"]):
                continue
            x,y=ler_intervalo(*str(r["Horario"]).split(" - ",1))
            if r["Titular"]==p and intervals_overlap(a,b,x,y):
                indisponivel=True
                break
            if r["Substituto"]==p:
                extras.append(dict(evento,a=x,b=y,turno=r["Turno"]))
        if indisponivel or any(conflito_eventos(evento,e,intervalo) for e in extras):
            continue
        carga=len({(e["a"],e["b"]) for e in ocup if e["tipo"]=="Regular"})+len(extras)
        if carga+1>int(pr["Max_Aulas_Dia"]):
            continue
        mesma=any(r["Disciplina"]==aula["Disciplina"] and p in nomes_docentes(r["Professor"]) for r in matriz.to_dict("records"))
        elegiveis.append({"Professor":p,"Experiência na matriz": "Mesma disciplina" if mesma else "Outra disciplina","Aulas no dia após substituição":carga+1})
    return pd.DataFrame(elegiveis,columns=["Professor","Experiência na matriz","Aulas no dia após substituição"]).sort_values(["Experiência na matriz","Aulas no dia após substituição","Professor"]).reset_index(drop=True)

def consultar_cadastro_unidades():
    if not api_config():
        return [],[]
    inst=str(uuid.UUID(st.session_state["_workspace_loaded"]))
    token=token_atual()
    unidades=api_request("/rest/v1/unidades_cadastro?select=*&instituicao_id=eq."+inst+"&order=nome",token=token) or []
    coordenadores=api_request("/rest/v1/coordenadores_cadastro?select=*&instituicao_id=eq."+inst+"&order=nome",token=token) or []
    return unidades,coordenadores

def consultar_ambiente_unidade(uid):
    inst=str(uuid.UUID(st.session_state["_workspace_loaded"]))
    uid=str(uuid.UUID(uid))
    linhas=api_request("/rest/v1/ambientes_unidades?select=*&instituicao_id=eq."+inst+"&unidade_id=eq."+uid,token=token_atual()) or []
    if len(linhas)!=1:
        raise ValueError("Provisionamento da unidade não confirmado.")
    return linhas[0]

def consultar_docentes_institucionais():
    inst=str(uuid.UUID(st.session_state["_workspace_loaded"]))
    token=token_atual()
    docentes=api_request("/rest/v1/docentes_institucionais?select=*&instituicao_id=eq."+inst+"&order=nome",token=token) or []
    vinculos=api_request("/rest/v1/docentes_unidades?select=*&instituicao_id=eq."+inst,token=token) or []
    return docentes,vinculos

def quadro_vinculos_docentes(docentes,vinculos,unidades):
    nomes={d["id"]:d for d in docentes}
    unidades_id={u["id"]:u for u in unidades}
    saida=[]
    for v in vinculos:
        d=nomes.get(v["docente_id"],{})
        u=unidades_id.get(v["unidade_id"],{})
        saida.append({"Professor":d.get("nome","Não identificado"),"Código interno":d.get("codigo_interno",""),"Unidade":u.get("nome","Não identificada"),"Segmento":v.get("segmento",""),"Turno":v.get("turno","A definir"),"Vínculo ativo":bool(v.get("ativo") and d.get("ativo")),"Nome na grade anterior":v.get("nome_legado") or ""})
    return pd.DataFrame(saida,columns=["Professor","Código interno","Unidade","Segmento","Turno","Vínculo ativo","Nome na grade anterior"]).sort_values(["Professor","Unidade"]).reset_index(drop=True)

def segmento_remuneracao(segmento):
    # A classificação vem da turma efetivamente coberta, não do cargo do substituto.
    t=texto_celula(segmento).casefold()
    if t.startswith(("médio","medio","ensino médio","ensino medio")):
        return "Ensino Médio"
    if re.match(r"^(?:ensino\s+)?fund(?:amental)?\s+(?:ii|2)(?:\s|$)",t) or "anos finais" in t:
        return "Ensino Fundamental II"
    if re.match(r"^(?:ensino\s+)?fund(?:amental)?\s+(?:i|1)(?:\s|$)",t) or "anos iniciais" in t:
        return "Ensino Fundamental I"
    if t.startswith(("infantil","educação infantil","educacao infantil")):
        return "Educação Infantil"
    if t in ("fundamental","ensino fundamental"):
        return "Fundamental — etapa a conferir"
    return "Segmento a conferir"

def substituicao_hora_aula_valida(r):
    # Registros anteriores à configuração variável pertencem à regra legada de 50 min.
    previsto=r.get("Minutos_Hora_Aula")
    if pd.isna(previsto) or previsto=="":
        previsto=50
    try:
        realizado=float(r["Minutos"])
        esperado=float(previsto)
        return 0<esperado<=180 and esperado==int(esperado) and realizado==esperado
    except (TypeError,ValueError,KeyError,OverflowError):
        return False

def resumo_substituicoes_segmentos(profs,registros):
    """Uma linha por docente e segmento, incluindo zeros e duração registrada."""
    segmentos=["Educação Infantil","Ensino Fundamental I","Ensino Fundamental II","Ensino Médio"]
    linhas=registros.to_dict("records")
    for r in linhas:
        seg=segmento_remuneracao(r.get("Segmento"))
        if seg not in segmentos:
            segmentos.append(seg)
    nomes=sorted({texto_celula(p) for p in profs.get("Professor",[]) if texto_celula(p)} |
                 {texto_celula(r.get("Substituto")) for r in linhas if texto_celula(r.get("Substituto"))},key=str.casefold)
    saida=[]
    for p in nomes:
        for seg in segmentos:
            itens=[r for r in linhas if texto_celula(r.get("Substituto"))==p and segmento_remuneracao(r.get("Segmento"))==seg]
            realizadas=[r for r in itens if r.get("Status")=="Realizada"]
            validas=[r for r in realizadas if substituicao_hora_aula_valida(r)]
            minutos=sum(int(r["Minutos"]) for r in realizadas if pd.notna(r.get("Minutos")))
            pendentes=len(realizadas)-len(validas) if seg in segmentos[:4] else len(realizadas)
            saida.append({"Professor":p,"Segmento":seg,"Confirmadas":sum(r.get("Status")=="Confirmada" for r in itens),"Realizadas":len(realizadas),"Canceladas":sum(r.get("Status")=="Cancelada" for r in itens),"Horas-aula":len(validas),"Minutos realizados":minutos,"Conferir antes da folha":pendentes})
    return pd.DataFrame(saida,columns=["Professor","Segmento","Confirmadas","Realizadas","Canceladas","Horas-aula","Minutos realizados","Conferir antes da folha"])

def resumo_substituicoes_docentes(profs,registros):
    """Inclui a lista inteira de docentes, inclusive zeros e antigos nomes
    preservados no histórico. Conta tempos de aula, não eventos de ausência."""
    nomes={texto_celula(p) for p in profs.get("Professor",[]) if texto_celula(p)}
    linhas=registros.to_dict("records")
    for r in linhas:
        for k in ("Titular","Substituto"):
            p=texto_celula(r.get(k))
            if p:
                nomes.update(nomes_docentes(p))
    saida=[]
    for p in sorted(nomes,key=str.casefold):
        recebidas=[r for r in linhas if texto_celula(r.get("Substituto"))==p]
        realizadas=[r for r in recebidas if r.get("Status")=="Realizada"]
        ausencias=[r for r in linhas if p in nomes_docentes(texto_celula(r.get("Titular"))) and r.get("Status") in ("Confirmada","Realizada")]
        minutos=sum(int(r["Minutos"]) for r in realizadas)
        contagem={s:sum(segmento_remuneracao(r.get("Segmento"))==s and substituicao_hora_aula_valida(r) for r in realizadas) for s in ("Educação Infantil","Ensino Fundamental I","Ensino Fundamental II","Ensino Médio")}
        saida.append({"Professor":p,"Infantil (h/a)":contagem["Educação Infantil"],"Fund. I (h/a)":contagem["Ensino Fundamental I"],"Fund. II (h/a)":contagem["Ensino Fundamental II"],"Médio (h/a)":contagem["Ensino Médio"],"Total h/a":sum(contagem.values()),"Conferir antes da folha":len(realizadas)-sum(contagem.values()),"Confirmadas":sum(r.get("Status")=="Confirmada" for r in recebidas),"Realizadas":len(realizadas),"Canceladas":sum(r.get("Status")=="Cancelada" for r in recebidas),"Minutos realizados":minutos,"Horas realizadas":f"{minutos//60}h{minutos%60:02d}","Aulas próprias com cobertura ativa":len(ausencias)})
    return pd.DataFrame(saida,columns=["Professor","Infantil (h/a)","Fund. I (h/a)","Fund. II (h/a)","Médio (h/a)","Total h/a","Conferir antes da folha","Confirmadas","Realizadas","Canceladas","Minutos realizados","Horas realizadas","Aulas próprias com cobertura ativa"])

def identidade_responsavel_substituicao():
    u=st.session_state.get("_auth",{}).get("user",{})
    uid=str(u.get("id","sessao-local"))
    # E-mail da conta autenticada identifica o responsável; não é autorização por nome.
    return str(u.get("email") or uid),uid

def salvar_cadastro_substituicao(chave,df):
    anterior=st.session_state[chave].copy()
    st.session_state[chave]=df.reset_index(drop=True)
    ok,msg=salvar_em_disco()
    if not ok:
        st.session_state[chave]=anterior
        st.error(msg)
    return ok

def conflitos_integrados(grade,coord,ap,esc,externos,professores,turmas,bloqueios,intervalo):
    eventos,erros=eventos_compartilhados_integracao(grade,coord,ap,esc,externos,professores,turmas)
    for e in eventos:
        if e["tipo"]=="Regular":
            continue
        for r in bloqueios.to_dict("records"):
            if r["Professor"] in e["professores"] and r["Dia"]==e["dia"]:
                try:
                    a,b=ler_intervalo(r["Inicio"],r["Fim"])
                    if intervals_overlap(a,b,e["a"],e["b"]):
                        erros.append({"Modulo A":e["tipo"],"Modulo B":"Disponibilidade","Dia":e["dia"],"Recurso":r["Professor"],"Evento A":e["rotulo"],"Evento B":"","Problema":"Bloqueio individual"})
                except ValueError as exc:
                    erros.append({"Modulo A":e["tipo"],"Modulo B":"Disponibilidade","Dia":e["dia"],"Recurso":r["Professor"],"Evento A":e["rotulo"],"Evento B":"","Problema":str(exc)})
    por_dia={}
    for e in eventos:
        por_dia.setdefault(e["dia"],[]).append(e)
    for dia,lista in por_dia.items():
        for i,e in enumerate(lista):
            for f in lista[i+1:]:
                if e["tipo"]==f["tipo"]=="Regular":
                    continue
                for recurso,problema in conflito_eventos(e,f,intervalo):
                    erros.append({"Modulo A":e["tipo"],"Modulo B":f["tipo"],"Dia":dia,"Recurso":recurso,"Evento A":e["rotulo"],"Evento B":f["rotulo"],"Problema":problema})
    return pd.DataFrame(erros,columns=["Modulo A","Modulo B","Dia","Recurso","Evento A","Evento B","Problema"]).drop_duplicates().reset_index(drop=True)

def comparar_regular_acompanhamento(grade,acompanhamentos,turmas,historico=False):
    """Diagnóstico observacional; padrões não são restrições obrigatórias."""
    colunas=["Professor","Professor comparado","Disciplina","Séries","Turno de origem","Dia","Início","Fim","Sala","Docente na grade","Aulas no mesmo dia","Aulas no turno de origem no dia","Séries com vínculo na disciplina","Choque docente","Choque sala","Menor distância regular (min)","Situação"]
    linhas=[]
    reg=[]
    series=dict(zip(turmas["Turma"],turmas["Serie"]))
    for g in grade.to_dict("records"):
        a,b=ler_intervalo(*str(g["Horario"]).split(" - ",1))
        reg.append(dict(g,_a=a,_b=b,_profs=set(nomes_docentes(g["Professor"])),_serie=series.get(g["Turma"],"")))
    conhecidos={p for g in reg for p in g["_profs"]}
    for r in acompanhamentos.to_dict("records"):
        p=texto_celula(r.get("Professor"))
        antigo=texto_celula(r.get("Professor_Origem"))
        comparado=antigo if historico and antigo in conhecidos else p
        vinculados=[g for g in reg if comparado in g["_profs"]]
        alvo={x.strip() for x in texto_celula(r.get("Series_Atendidas")).split(",") if x.strip()}
        origem=texto_celula(r.get("Turno_Origem"))
        disc=texto_celula(r.get("Disciplina"))
        d=texto_celula(r.get("Dia"))
        mesmo=[g for g in vinculados if g["Dia"]==d]
        origens=[g for g in mesmo if g["Turno"]==origem]
        ligadas={g["_serie"] for g in vinculados if g["Turno"]==origem and g["Disciplina"]==disc}&alvo
        try:
            a,b=ler_intervalo(r.get("Inicio"),r.get("Fim"))
            if d not in DIAS_SEMANA:
                raise ValueError("Dia inválido")
            choque=any(intervals_overlap(a,b,g["_a"],g["_b"]) for g in mesmo)
            sala=texto_celula(r.get("Sala"))
            choque_sala=bool(sala and any(g["Dia"]==d and texto_celula(g["Sala"])==sala and intervals_overlap(a,b,g["_a"],g["_b"]) for g in reg))
            lacuna=min((max(0,a-g["_b"],g["_a"]-b) for g in mesmo),default=None)
            situacao="Conferir choque" if choque or choque_sala else "Sem correspondência nominal" if not vinculados else "Sem choque na grade regular"
        except (ValueError,TypeError,KeyError):
            choque=choque_sala=None
            lacuna=None
            situacao="Horário de referência a conferir"
        linhas.append({"Professor":p,"Professor comparado":comparado,"Disciplina":disc,"Séries":texto_celula(r.get("Series_Atendidas")),"Turno de origem":origem,"Dia":d,"Início":texto_celula(r.get("Inicio")),"Fim":texto_celula(r.get("Fim")),"Sala":texto_celula(r.get("Sala")),"Docente na grade":bool(vinculados),"Aulas no mesmo dia":len({(g["_a"],g["_b"]) for g in mesmo}),"Aulas no turno de origem no dia":len({(g["_a"],g["_b"]) for g in origens}),"Séries com vínculo na disciplina":", ".join(sorted(ligadas)),"Choque docente":choque,"Choque sala":choque_sala,"Menor distância regular (min)":lacuna,"Situação":situacao})
    return pd.DataFrame(linhas,columns=colunas)

def custo_proximidade_acompanhamento(evento,regulares):
    """Preferência por dias de trabalho e menor intervalo ocioso."""
    mesmo=[f for f in regulares if f["dia"]==evento["dia"] and evento["professores"]&f["professores"]]
    if not mesmo:
        return 16
    distancia=min(max(0,evento["a"]-f["b"],f["a"]-evento["b"]) for f in mesmo)
    return min(15,distancia//20)

def gerar_acompanhamentos(df,grade,coord,esc,externos,professores,turmas,bloqueios,salas,intervalo,preferir_proximidade=True):
    if df.empty:
        return None,"Cadastre os acompanhamentos."
    salas=sorted({texto_celula(x) for x in salas if texto_celula(x)})
    if not salas:
        return None,"Informe pelo menos uma sala autorizada."
    fixos,erros=eventos_compartilhados_integracao(grade,coord,df.iloc[:0],esc,externos,professores,turmas)
    if erros:
        return None,"Revise os compromissos aprovados: "+erros[0]["Problema"]
    tempos={}
    for turno in ("Manhã","Tarde"):
        seg=next((x for x in horarios_configurados() if x=="Fund II "+turno),None)
        if not seg:
            seg=next((x for x in horarios_configurados() if x.endswith(turno)),None)
        tempos[turno]=horarios_configurados().get(seg,[])
    modelo=cp_model.CpModel()
    opcoes=[]
    recursos={}
    custo=[]
    bloqueios_lista=bloqueios.to_dict("records")
    regulares=[f for f in fixos if f["tipo"]=="Regular"]
    def eh_bloqueado(e):
        for r in bloqueios_lista:
            if r["Professor"] in e["professores"] and r["Dia"]==e["dia"]:
                a,b=ler_intervalo(r["Inicio"],r["Fim"])
                if intervals_overlap(a,b,e["a"],e["b"]):
                    return True
        return False
    for i,r in enumerate(df.to_dict("records")):
        origem=texto_celula(r.get("Turno_Origem"))
        if origem not in ("Manhã","Tarde"):
            return None,"Informe o turno de origem dos alunos na linha "+str(i+1)+"."
        turno="Tarde" if origem=="Manhã" else "Manhã"
        p=texto_celula(r.get("Professor"))
        if not p or p not in professores.index:
            return None,"Professor pendente no acompanhamento da linha "+str(i+1)+"."
        if booleano_celula(r.get("Fixar")):
            if texto_celula(r.get("Sala")) not in salas:
                return None,"A sala de um atendimento fixado não está autorizada."
            candidatos=[dict(r)]
        else:
            candidatos=[]
            for d in DIAS_SEMANA:
                for h in tempos[turno]:
                    if turno=="Tarde" and d in ("Segunda","Sexta") and h["aula"]=="6ª Aula" and st.session_state.regras.get("bloquear_extensao",False):
                        continue
                    if time_to_min(h["fim"])-time_to_min(h["inicio"])!=50:
                        continue
                    for sala in salas:
                        candidatos.append(dict(r,Dia=d,Inicio=h["inicio"],Fim=h["fim"],Sala=sala))
        vs=[]
        ultimo_erro=""
        for k,c in enumerate(candidatos):
            try:
                e=atividade_evento(c,"Acompanhamento",professores,turmas)
                if eh_bloqueado(e) or any(conflito_eventos(e,f,intervalo) for f in fixos):
                    continue
            except (ValueError,TypeError,KeyError) as exc:
                ultimo_erro=str(exc)
                continue
            v=modelo.NewBoolVar(f"ap_{i}_{k}")
            vs.append(v)
            opcoes.append((v,c))
            inicio=DIAS_SEMANA.index(e["dia"])*1440+e["a"]
            iv=modelo.NewOptionalIntervalVar(inicio,50,inicio+50,v,f"ap_i_{i}_{k}")
            for chave in [("prof",x) for x in e["professores"]]+[("sala",e["sala"])]+[("publico",x) for x in e["publico"]]:
                recursos.setdefault(chave,[]).append(iv)
            e["var"]=v
            custo.append((40*int(c["Dia"]!=r.get("Dia"))+20*int(c["Inicio"]!=r.get("Inicio"))+5*int(c["Sala"]!=r.get("Sala")))*v)
            if preferir_proximidade:
                custo.append(custo_proximidade_acompanhamento(e,regulares)*v)
            recursos.setdefault(("candidatos_prof",p),[]).append(e)
        if not vs:
            return None,f"Sem horário viável para {p}, {r.get('Disciplina','')}, {r.get('Series_Atendidas','')}. "+ultimo_erro
        modelo.Add(sum(vs)==1)
    for chave,lista in recursos.items():
        if chave[0]=="candidatos_prof":
            for i,e in enumerate(lista):
                for f in lista[i+1:]:
                    if e["dia"]==f["dia"] and e["turno"]!=f["turno"] and any("Intervalo" in motivo for _,motivo in conflito_eventos(e,f,intervalo)):
                        modelo.Add(e["var"]+f["var"]<=1)
        elif len(lista)>1:
            modelo.AddNoOverlap(lista)
    modelo.Minimize(sum(custo))
    solver=cp_model.CpSolver()
    solver.parameters.max_time_in_seconds=30.0
    status=solver.Solve(modelo)
    if status not in (cp_model.OPTIMAL,cp_model.FEASIBLE):
        return None,"Nenhuma proposta encontrada no limite de cálculo." if status==cp_model.UNKNOWN else "Não existe combinação compatível com as restrições informadas."
    saida=pd.DataFrame([r for v,r in opcoes if solver.Value(v)],columns=df.columns)
    auditoria=conflitos_integrados(grade,coord,saida,esc,externos,professores,turmas,bloqueios,intervalo)
    rel=auditoria[(auditoria["Modulo A"]=="Acompanhamento")|(auditoria["Modulo B"]=="Acompanhamento")]
    if len(saida)!=len(df) or not rel.empty:
        return None,"Auditoria rejeitou a proposta de acompanhamento."
    return saida,"Proposta viável, sem alteração da grade regular."

def gerar_grade_ortools(referencia=None,limite_segundos=None):
    """Solver CP-SAT com Relógio Único (cruzamento exato de minutos entre turnos/intervalos)."""
    if any(st.session_state[k].empty for k in ["turmas_df", "professores_df", "matriz_df"]):
        return None, "Preencha turmas, professores e matriz curricular antes de gerar."
    model = cp_model.CpModel()
    try:
        referencia_indexada = indexar_grade_comparacao(referencia) if referencia is not None else {}
    except ValueError as e:
        return None,str(e)
    manter_disciplina = []
    manter_exata = []
    turmas_df = st.session_state.turmas_df
    matriz_df = st.session_state.matriz_df.reset_index(drop=True)
    profs_df = st.session_state.professores_df.set_index("Professor")
    plantoes_df = st.session_state.plantoes_publicados_df
    escolinhas_df = st.session_state.escolinhas_publicadas_df
    protegida = st.session_state.grade_protegida_df

    # Validação antes da resolução: não ignorar referências inválidas.
    for df, campos, nome in [
        (turmas_df, ["Turma", "Segmento", "Turno", "Sala"], "Turmas"),
        (st.session_state.professores_df, ["Professor", "Max_Aulas_Dia"], "Professores"),
        (matriz_df, ["Turma", "Professor", "Disciplina", "Aulas_Semana"], "Matriz"),
    ]:
        for campo in campos:
            if df[campo].isna().any() or df[campo].astype(str).str.strip().eq("").any():
                return None, f"{nome}: preencha o campo {campo} em todas as linhas."
    if turmas_df["Turma"].duplicated().any() or profs_df.index.duplicated().any():
        return None, "Existem turmas ou professores duplicados."
    if not set(matriz_df["Turma"]).issubset(set(turmas_df["Turma"])):
        return None, "A matriz contém turmas não cadastradas."
    docentes_matriz = {p for valor in matriz_df["Professor"] for p in nomes_docentes(valor)}
    if not docentes_matriz.issubset(set(profs_df.index)):
        return None, "A matriz contém professores não cadastrados."
    if not set(turmas_df["Segmento"]).issubset(horarios_configurados()):
        return None, "Há segmentos sem definição de horários."
    cargas = pd.to_numeric(matriz_df["Aulas_Semana"], errors="coerce")
    limites = pd.to_numeric(profs_df["Max_Aulas_Dia"], errors="coerce")
    if cargas.isna().any() or (cargas <= 0).any() or (cargas % 1 != 0).any():
        return None, "A carga semanal deve ser um número inteiro positivo."
    if limites.isna().any() or (limites <= 0).any() or (limites % 1 != 0).any():
        return None, "Informe limites diários inteiros e positivos."
    slots_por_turma = {}
    for _, row in turmas_df.iterrows():
        try:
            slots = obter_slots_ativos_turma(row)
        except (ValueError,TypeError,KeyError) as e:
            return None,str(e)
        if row["Segmento"].endswith(row["Turno"]) is False:
            return None, f"Turno incompatível com o segmento da turma {row['Turma']}."
        if st.session_state.regras["bloquear_extensao"] and row["Turno"] == "Tarde" and any(sl["Dia"] in ("Segunda", "Sexta") and sl["Aula"] == "6ª Aula" for sl in slots):
            return None, f"Revise os dias estendidos da turma {row['Turma']}: segunda e sexta não têm sexta aula neste modelo."
        slots_por_turma[row["Turma"]] = slots
    for turma, slots in slots_por_turma.items():
        carga = int(cargas[matriz_df["Turma"] == turma].sum())
        minimo=sum(sl.get("Obrigatorio",True) for sl in slots)
        if not minimo<=carga<=len(slots):
            return None, f"Matriz incompleta ou excedente: {turma} permite de {minimo} a {len(slots)} tempos e tem {carga} aulas cadastradas."

    try:
        grupos_linha, grupos_cfg = validar_grupos_compartilhados(matriz_df,st.session_state.grupos_compartilhados_df,slots_por_turma)
        fixas_efetivas = pd.concat([st.session_state.aulas_fixadas_df,fixacoes_da_protecao(protegida,turmas_df,slots_por_turma)],ignore_index=True).drop_duplicates()
        fixacoes = resolver_aulas_fixadas(fixas_efetivas,matriz_df,slots_por_turma,grupos_linha,grupos_cfg,int(st.session_state.regras["intervalo_min"]))
    except ValueError as e:
        return None,str(e)
    compromissos_prof = {p: [] for p in profs_df.index}
    pendencias_atividades = 0
    salas_fixadas = {}
    try:
        for fonte,df_fixo in (("Acompanhamento",plantoes_df),("Escolinha",escolinhas_df),("Outra unidade",st.session_state.compromissos_externos_df)):
            eventos,pendentes=compromissos_cadastrados(df_fixo,profs_df.index,fonte,externos=fonte=="Outra unidade")
            pendencias_atividades+=pendentes
            for p,d,a,b in eventos:
                if (d,a,b) not in compromissos_prof[p]:
                    compromissos_prof[p].append((d,a,b))
            # Sala física dos acompanhamentos aprovados, da mesma unidade da grade regular.
            if fonte in ("Acompanhamento","Escolinha"):
                for _,r in df_fixo.iterrows():
                    if fonte=="Escolinha" and not booleano_celula(r.get("Sala_Regular")):
                        continue
                    sala=texto_celula(r.get("Sala"))
                    if sala:
                        a,b=ler_intervalo(r["Inicio"],r["Fim"])
                        for d in texto_celula(r["Dia"]).split(","):
                            salas_fixadas.setdefault((sala,d.strip()),[]).append((a,b))
    except (ValueError,TypeError,KeyError) as e:
        return None,str(e)
    turnos_compromissos = {p:[(d,turno_intervalo(a,b),a,b) for d,a,b in lista if turno_intervalo(a,b)] for p,lista in compromissos_prof.items()}
    dias_atividades = {p:{d for d,a,b in lista} for p,lista in compromissos_prof.items()}

    # Bloqueios individuais e coordenação semanal cadastrada.
    coord_min = {p: 0 for p in profs_df.index}
    coord_fixa = {p: [] for p in profs_df.index}
    limites_turnos = {turno:(min(v),max(v)) for turno in ("Manhã","Tarde") for v in [[time_to_min(a[k]) for seg,aa in horarios_configurados().items() if seg.endswith(turno) for a in aa for k in ("inicio","fim")]] if v}
    for chave in ("disponibilidade_df", "coordenacao_df"):
        for _, linha in st.session_state[chave].iterrows():
            p, dia = linha["Professor"], linha["Dia"]
            try:
                ini, fim = time_to_min(str(linha["Inicio"])), time_to_min(str(linha["Fim"]))
                if not (0 <= ini < fim <= 1440) or p not in compromissos_prof or dia not in DIAS_SEMANA:
                    raise ValueError()
            except Exception:
                return None, f"Revise professor, dia e horário em {chave}."
            if chave == "coordenacao_df":
                if any(d == dia and intervals_overlap(ini, fim, a, b) for d,a,b in compromissos_prof[p]):
                    return None, f"Coordenação em conflito: {p}, {dia}."
                turnos_validos = [t for t,(a,b) in limites_turnos.items() if a<=ini<fim<=b and not bool(profs_df.loc[p,"Bloqueio_Manha" if t=="Manhã" else "Bloqueio_Tarde"])]
                if len(turnos_validos)!=1:
                    return None,f"Coordenação fixa fora de turno disponível: {p}, {dia}."
                coord_fixa[p].append((dia,turnos_validos[0],ini,fim))
                coord_min[p] = max(coord_min[p],fim - ini)
            compromissos_prof[p].append((dia, ini, fim))
    exigido = int(st.session_state.regras["coordenacao_min"])
    faltam = sorted(p for p in docentes_matriz if coord_min[p] < exigido)
    intervalo = int(st.session_state.regras["intervalo_min"])
    x = {}
    carga_disciplina = matriz_df.assign(_carga=cargas).groupby(["Turma","Disciplina"])["_carga"].sum().to_dict()
    carga_professor = {p:0 for p in docentes_matriz}
    for i,r in matriz_df.iterrows():
        grupo = grupos_linha.get(i)
        if grupo is None or i==grupos_cfg[grupo][0][0]:
            for p in nomes_docentes(r["Professor"]):
                carga_professor[p] += int(r["Aulas_Semana"])
    por_disciplina_dia = {}
    objetivo_calendario = []
    objetivo_preferencias = []
    objetivo_janelas = []
    preferencias = {p: [] for p in profs_df.index}
    for _, linha in st.session_state.preferencias_df.iterrows():
        try:
            p, dia = linha["Professor"], linha["Dia"]
            ini, fim = time_to_min(str(linha["Inicio"])), time_to_min(str(linha["Fim"]))
            peso = int(linha["Peso"])
            if p not in preferencias or dia not in DIAS_SEMANA or not 0 <= ini < fim <= 1440 or not 1 <= peso <= 5:
                raise ValueError()
            preferencias[p].append((dia,ini,fim,peso))
        except Exception:
            return None, "Revise os períodos de preferência e seus pesos (1 a 5)."
    perdas = {dia: 0 for dia in DIAS_SEMANA}
    periodo = st.session_state.periodo_letivo
    inicio_cal = pd.to_datetime(periodo.get("inicio"), errors="coerce")
    fim_cal = pd.to_datetime(periodo.get("fim"), errors="coerce")
    if pd.notna(inicio_cal) and pd.notna(fim_cal) and inicio_cal <= fim_cal:
        for data_cal in datas_suspensas(st.session_state.calendario_df):
            if inicio_cal <= data_cal <= fim_cal and data_cal.weekday() < 5:
                perdas[DIAS_SEMANA[data_cal.weekday()]] += 1
    alocacoes_por_turma_slot = {}
    alocacoes_por_sala = {}
    alocacoes_por_prof = {p: [] for p in profs_df.index}

    for m_idx, m_row in matriz_df.iterrows():
        turma = m_row["Turma"]
        prof = m_row["Professor"]
        profs = nomes_docentes(prof)
        grupo = grupos_linha.get(m_idx)
        principal = grupo is None or m_idx==grupos_cfg[grupo][0][0]
        qtd_aulas = int(m_row["Aulas_Semana"])
        if turma not in slots_por_turma or qtd_aulas <= 0:
            continue

        t_slots = slots_por_turma[turma]
        vars_desta_linha = []

        for s_idx, slot in enumerate(t_slots):
            chave_tempo = (slot["Dia"],slot["Min_Ini"],slot["Min_Fim"])
            if grupo is not None and chave_tempo not in grupos_cfg[grupo][1]:
                continue
            if any(bool(profs_df.loc[p,"Bloqueio_Manha" if slot["Turno"]=="Manhã" else "Bloqueio_Tarde"]) for p in profs):
                continue
            if any(c_dia==slot["Dia"] and intervals_overlap(slot["Min_Ini"],slot["Min_Fim"],c_ini,c_fim) for p in profs for c_dia,c_ini,c_fim in compromissos_prof[p]):
                continue
            if any(intervals_overlap(slot["Min_Ini"],slot["Min_Fim"],a,b) for a,b in salas_fixadas.get((str(slot["Sala"]),slot["Dia"]),[])):
                continue
            if any(conflito_coordenacao(slot,d,t,a,b,intervalo) for p in profs for d,t,a,b in coord_fixa[p]+turnos_compromissos[p]):
                continue

            var = model.NewBoolVar(f"x_{m_idx}_{s_idx}")
            x[(m_idx, s_idx)] = var
            anterior = referencia_indexada.get((str(turma).strip(),str(slot["Dia"]).strip(),slot["Inicio"]+" - "+slot["Fim"]))
            if referencia_indexada and anterior is not None:
                model.AddHint(var,int(anterior[0]==str(m_row["Disciplina"]).strip() and anterior[1]==profs and anterior[2]==str(slot["Sala"]).strip()))
            if anterior is not None and anterior[0]==str(m_row["Disciplina"]).strip():
                manter_disciplina.append(var)
                if anterior[1]==profs and anterior[2]==str(slot["Sala"]).strip():
                    manter_exata.append(var)
            if principal:
                for p in profs:
                    for dia_p, ini_p, fim_p, peso_p in preferencias[p]:
                        if dia_p == slot["Dia"] and intervals_overlap(ini_p,fim_p,slot["Min_Ini"],slot["Min_Fim"]):
                            objetivo_preferencias.append(peso_p * var)
            vars_desta_linha.append(var)
            por_disciplina_dia.setdefault((turma, m_row["Disciplina"], slot["Dia"]), []).append(var)
            if carga_disciplina[(turma,m_row["Disciplina"])] == 1 or (principal and any(carga_professor[p]==1 for p in profs)):
                objetivo_calendario.append(perdas[slot["Dia"]] * var)

            alocacoes_por_turma_slot.setdefault((turma, s_idx), []).append(var)
            alocacoes_por_sala.setdefault((slot["Sala"], slot["Dia"]), []).append((slot, var))
            if principal:
                for p in profs:
                    alocacoes_por_prof[p].append((slot,var))

        if len(vars_desta_linha) < qtd_aulas:
            return None, f"Impossível alocar {m_row['Disciplina']} ({prof}) na {turma}: precisa de {qtd_aulas} aulas, mas só há {len(vars_desta_linha)} horários livres compatíveis."
        model.Add(sum(vars_desta_linha) == qtd_aulas)

    for i,j in fixacoes:
        if (i,j) not in x:
            return None,"Uma aula fixada está incompatível com bloqueios, atividades ou coordenação: "+str(matriz_df.loc[i,"Turma"])+" / "+str(matriz_df.loc[i,"Disciplina"])
        model.Add(x[(i,j)]==1)
    # Sincroniza todos os participantes de um grupo por dia e minuto exatos.
    for grupo,(indices,comuns) in grupos_cfg.items():
        por_indice = {}
        for i in indices:
            turma = matriz_df.loc[i,"Turma"]
            por_indice[i] = {(sl["Dia"],sl["Min_Ini"],sl["Min_Fim"]):x[(i,j)] for j,sl in enumerate(slots_por_turma[turma]) if (i,j) in x}
        for tempo in comuns:
            vs = [por_indice[i].get(tempo) for i in indices]
            presentes = [v for v in vs if v is not None]
            if len(presentes)!=len(indices):
                for v in presentes:
                    model.Add(v==0)
            elif presentes:
                for v in presentes[1:]:
                    model.Add(v==presentes[0])

    # O currículo define a carga semanal. Tempos opcionais só podem ocorrer
    # após os anteriores, sem janelas para alunos dentro do dia.
    for turma,slots in slots_por_turma.items():
        anteriores={}
        for j,sl in enumerate(slots):
            vs=alocacoes_por_turma_slot.get((turma,j),[])
            if sl.get("Obrigatorio",True):
                if not vs:
                    return None,"Nenhuma aula disponível para um dos tempos obrigatórios de "+str(turma)
                model.Add(sum(vs)==1)
            else:
                if vs:
                    model.Add(sum(vs)<=1)
                    if sl["Dia"] in anteriores:
                        model.Add(sum(vs)<=anteriores[sl["Dia"]])
            anteriores[sl["Dia"]]=sum(vs)

    def compactar_ocupacoes(lista,nome):
        por_tempo={}
        for sl,v in lista:
            chave=(sl["Dia"],sl["Turno"],sl["Min_Ini"],sl["Min_Fim"])
            por_tempo.setdefault(chave,[]).append((sl,v))
        saida=[]
        for pares in por_tempo.values():
            sl=pares[0][0]
            if len(pares)==1:
                saida.append((sl,pares[0][1]))
            else:
                ativo=model.NewBoolVar(nome)
                # A igualdade com uma variável booleana também impede dois
                # eventos distintos no mesmo intervalo exato.
                model.Add(sum(v for _,v in pares)==ativo)
                saida.append((sl,ativo))
        return saida

    for ocupacoes in alocacoes_por_sala.values():
        agrupadas=compactar_ocupacoes(ocupacoes,"sala_ocupada")
        for i,(s1,v1) in enumerate(agrupadas):
            for s2,v2 in agrupadas[i+1:]:
                if intervals_overlap(s1["Min_Ini"],s1["Min_Fim"],s2["Min_Ini"],s2["Min_Fim"]):
                    model.Add(v1+v2<=1)

    for prof,lista in alocacoes_por_prof.items():
        lista_slot_var=compactar_ocupacoes(lista,"docente_ocupado")
        alocacoes_por_prof[prof]=lista_slot_var
        por_dia={}
        for sl,v in lista_slot_var:
            por_dia.setdefault(sl["Dia"],[]).append((sl,v))
        for pares in por_dia.values():
            for i,(slot1,var1) in enumerate(pares):
                for slot2,var2 in pares[i+1:]:
                    if intervals_overlap(slot1["Min_Ini"],slot1["Min_Fim"],slot2["Min_Ini"],slot2["Min_Fim"]):
                        model.Add(var1+var2<=1)
                    elif slot1["Turno"]!=slot2["Turno"]:
                        manha,tarde=(slot1,slot2) if slot1["Turno"]=="Manhã" else (slot2,slot1)
                        if tarde["Min_Ini"]-manha["Min_Fim"]<intervalo:
                            model.Add(var1+var2<=1)
            model.Add(sum(v for _,v in pares)<=int(profs_df.loc[prof,"Max_Aulas_Dia"]))

    # A coordenação é planejada junto às aulas. Horários manuais suficientes
    # são mantidos; um bloco parcial não substitui os minutos consecutivos.
    escolhas_coord = []
    objetivo_dias_coord = []
    for p in faltam:
        candidatos = janelas_coordenacao(horarios_configurados(),exigido,compromissos_prof[p],profs_df.loc[p])
        if not candidatos:
            return None,f"Não há janela de {exigido} minutos para coordenação de {p}."
        regulares = list(alocacoes_por_prof[p])
        por_dia = {dia:[] for dia in DIAS_SEMANA}
        for dia,turno,ini,fim in candidatos:
            cs = {"Dia":dia,"Turno":turno,"Min_Ini":ini,"Min_Fim":fim}
            if any(conflito_coordenacao(cs,d,t,a,b,intervalo) for d,t,a,b in coord_fixa[p]+turnos_compromissos[p]):
                continue
            v = model.NewBoolVar("coord")
            for sl,w in regulares:
                if conflito_coordenacao(sl,dia,turno,ini,fim,intervalo):
                    model.Add(v+w<=1)
            por_dia[dia].append(v)
            escolhas_coord.append((p,dia,ini,fim,v))
            alocacoes_por_prof[p].append((cs,v))
        vars_p = [v for vv in por_dia.values() for v in vv]
        if not vars_p:
            return None,f"Coordenação incompatível com os horários fixos de {p}."
        model.Add(sum(vars_p)==1)
        for dia,vs in por_dia.items():
            if not vs or dia in dias_atividades[p] or any(d==dia for d,t,a,b in coord_fixa[p]):
                continue
            aulas_dia = [v for sl,v in regulares if sl["Dia"]==dia]
            if aulas_dia:
                ativo = model.NewBoolVar("aulas_dia_coord")
                model.AddMaxEquality(ativo,aulas_dia)
                extra = model.NewBoolVar("dia_extra_coord")
                model.Add(extra>=sum(vs)-ativo)
                objetivo_dias_coord.append(extra)
            else:
                objetivo_dias_coord.extend(vs)
    for lista in por_disciplina_dia.values():
        model.Add(sum(lista) <= 2)
    # Minimiza tempo ocioso entre aulas regulares do mesmo turno.
    # Não contabiliza como janela o intervalo entre turnos.
    peso_janela = int(st.session_state.regras.get("peso_janelas", 1))
    if peso_janela:
        for prof, alocacoes in alocacoes_por_prof.items():
            for dia in DIAS_SEMANA:
                for turno in ("Manhã","Tarde"):
                    pares = [(sl,v) for sl,v in alocacoes if sl["Dia"] == dia and sl["Turno"] == turno]
                    if not pares:
                        continue
                    ativo = model.NewBoolVar(f"ativo_{prof}_{dia}_{turno}")
                    model.AddMaxEquality(ativo,[v for sl,v in pares])
                    inicios, fins = [], []
                    for sl,v in pares:
                        a = model.NewIntVar(0,1440,"inicio_cond")
                        b = model.NewIntVar(0,1440,"fim_cond")
                        model.Add(a == sl["Min_Ini"]).OnlyEnforceIf(v)
                        model.Add(a == 1440).OnlyEnforceIf(v.Not())
                        model.Add(b == sl["Min_Fim"]).OnlyEnforceIf(v)
                        model.Add(b == 0).OnlyEnforceIf(v.Not())
                        inicios.append(a)
                        fins.append(b)
                    primeiro = model.NewIntVar(0,1440,"primeiro")
                    ultimo = model.NewIntVar(0,1440,"ultimo")
                    model.AddMinEquality(primeiro,inicios)
                    model.AddMaxEquality(ultimo,fins)
                    janela = model.NewIntVar(0,1440,"janela")
                    model.Add(janela == ultimo-primeiro-sum((sl["Min_Fim"]-sl["Min_Ini"])*v for sl,v in pares)).OnlyEnforceIf(ativo)
                    model.Add(janela == 0).OnlyEnforceIf(ativo.Not())
                    objetivo_janelas.append(janela)
    custo_secundario = 50*sum(objetivo_calendario) + 50*sum(objetivo_preferencias) + peso_janela*sum(objetivo_janelas) + 100*sum(objetivo_dias_coord)
    if referencia_indexada:
        # Limites superiores conservadores garantem prioridade lexicográfica:
        # disciplina no mesmo horário, depois professor/sala, depois preferências.
        teto = 50*len(objetivo_calendario)*max(perdas.values(),default=0)+250*len(objetivo_preferencias)+1440*abs(peso_janela)*len(objetivo_janelas)+100*len(objetivo_dias_coord)
        peso_exato = teto+1
        peso_disc = (len(referencia_indexada)+1)*peso_exato
        model.Minimize(custo_secundario-peso_exato*sum(manter_exata)-peso_disc*sum(manter_disciplina))
    else:
        model.Minimize(custo_secundario)
    erro_modelo = model.Validate()
    if erro_modelo:
        return None,"Modelo matemático inválido: "+erro_modelo
    solver = cp_model.CpSolver()
    padrao = 90.0 if len(x)>5000 else (30.0 if referencia_indexada else 15.0)
    solver.parameters.max_time_in_seconds = max(1.0,min(180.0,float(limite_segundos if limite_segundos is not None else padrao)))
    status = solver.Solve(model)

    if status == cp_model.UNKNOWN:
        return None, "Limite de processamento atingido sem conclusão. Não significa que a grade seja impossível."
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, "O otimizador não encontrou combinação sem choque. Verifique bloqueios de turno ou excesso de carga."

    resultado = []
    for (m_idx, s_idx), var in x.items():
        if solver.Value(var) == 1:
            m_row = matriz_df.loc[m_idx]
            slot = slots_por_turma[m_row["Turma"]][s_idx]
            resultado.append({
                "Sala": slot["Sala"],
                "Turma": slot["Turma"],
                "Segmento": slot["Segmento"],
                "Turno": slot["Turno"],
                "Dia": slot["Dia"],
                "Aula": slot["Aula"],
                "Horario": f"{slot['Inicio']} - {slot['Fim']}",
                "Disciplina": m_row["Disciplina"],
                "Professor": m_row["Professor"]
            })

    qualidade = "Otimização concluída." if status == cp_model.OPTIMAL else "Solução viável; melhoria adicional pode ser possível."
    formato_h = lambda m:f"{m//60:02d}:{m%60:02d}"
    coord_resultado = [{"Professor":p,"Dia":d,"Inicio":formato_h(a),"Fim":formato_h(b)} for p,d,a,b,v in escolhas_coord if solver.Value(v)]
    grade_final = pd.DataFrame(resultado,columns=SCHEMAS["grade_gerada_df"])
    coord_final = pd.DataFrame(coord_resultado,columns=SCHEMAS["coordenacao_gerada_df"])
    erros = auditar_solucao(grade_final,coord_final,matriz_df,turmas_df,profs_df,st.session_state.grupos_compartilhados_df,fixas_efetivas,coord_fixa,compromissos_prof,intervalo,exigido)
    if not conferir_protecao(grade_final,protegida):
        erros.append("A grade protegida sofreu alteração.")
    integracao=conflitos_integrados(grade_final,pd.concat([st.session_state.coordenacao_df,coord_final],ignore_index=True),plantoes_df,escolinhas_df,st.session_state.compromissos_externos_df,profs_df,turmas_df,st.session_state.disponibilidade_df,intervalo)
    rel=integracao[integracao["Modulo A"].isin(["Regular","Coordenação"]) | integracao["Modulo B"].isin(["Regular","Coordenação"])]
    if not rel.empty:
        erros.extend(rel["Problema"].tolist())
    if erros:
        return None,"Auditoria pós-cálculo rejeitou a proposta: "+"; ".join(erros[:10])
    st.session_state["_coord_resultado_temporario"] = coord_final
    aviso = f" Atenção: {pendencias_atividades} atividade(s) sem professor definido não puderam ser cruzadas." if pendencias_atividades else ""
    if st.session_state.plantoes_publicados_df.empty or st.session_state.escolinhas_publicadas_df.empty:
        aviso += " Módulos complementares sem horários aprovados não foram usados como bloqueios."
    return grade_final, "Auditoria pós-cálculo aprovada para as restrições modeladas. " + qualidade + aviso

# ==============================================================================
# 4. GERADOR DE PDF A4 DUPLO PARA PORTAS DAS SALAS (MANHÃ + TARDE)
# ==============================================================================
class PDFPortaSala(FPDF):
    def __init__(self, brand_cfg):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.brand = brand_cfg
        self.c_prim = hex_to_rgb(brand_cfg["cor_primaria"])
        self.c_sec = hex_to_rgb(brand_cfg["cor_secundaria"])
        self.c_dest = hex_to_rgb(brand_cfg["cor_destaque"])

    def desenhar_cabecalho_institucional(self, sala_nome):
        self.set_fill_color(*self.c_prim)
        self.rect(10, 8, 190, 20, style="F")
        self.set_fill_color(*self.c_dest)
        self.rect(10, 28, 190, 2, style="F")

        x_text = 14
        if self.brand.get("logo_documento_bytes") or self.brand.get("logo_bytes"):
            try:
                img_stream = io.BytesIO(self.brand.get("logo_documento_bytes") or self.brand["logo_bytes"])
                self.image(img_stream, x=13, y=10, h=16)
                x_text = 34
            except Exception:
                pass

        self.set_xy(x_text, 10)
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 12)
        self.cell(125, 6, self.brand["escola_nome"][:55], ln=True)

        self.set_x(x_text)
        self.set_font("Helvetica", "", 9)
        self.cell(125, 5, self.brand["subtitulo"][:65], ln=False)

        self.set_xy(155, 11)
        self.set_fill_color(*self.c_dest)
        self.set_text_color(20, 20, 20)
        self.set_font("Helvetica", "B", 13)
        self.cell(40, 12, sala_nome.upper(), border=0, align="C", fill=True)

    def desenhar_bloco_turno(self, y_start, titulo_turno, turma_row, grade_df):
        self.set_xy(10, y_start)
        if turma_row is None:
            self.set_fill_color(240, 240, 240)
            self.set_text_color(100, 100, 100)
            self.set_font("Helvetica", "B", 10)
            self.cell(190, 10, f"{titulo_turno}: SALA LIVRE / SEM TURMA VINCULADA NESTE TURNO", border=1, align="C", fill=True)
            return

        turma_nome = turma_row["Turma"]
        seg = turma_row["Segmento"]

        self.set_fill_color(*self.c_sec)
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 10)
        self.cell(190, 8, f"  {titulo_turno.upper()}  |  TURMA: {turma_nome} ({seg})", border=0, ln=True, fill=True)

        col_widths = [28, 32.4, 32.4, 32.4, 32.4, 32.4]
        headers = ["Horário"] + DIAS_SEMANA
        self.set_x(10)
        self.set_fill_color(230, 230, 230)
        self.set_text_color(20, 20, 20)
        self.set_font("Helvetica", "B", 8.5)
        for w, h in zip(col_widths, headers):
            self.cell(w, 7, h, border=1, align="C", fill=True)
        self.ln()

        slots_seg = horarios_configurados()[seg]
        aulas_publicadas={(r["Dia"],r["Aula"]) for r in grade_df[grade_df["Turma"]==turma_nome].to_dict("records")}
        dias_6 = [d.strip() for d in str(turma_row["Dias_6_Aula"]).split(",") if d.strip()]

        for s in slots_seg:
            aula_lbl = s["aula"]
            horario_lbl = f"{s['inicio']}-{s['fim']}"
            self.set_x(10)
            self.set_font("Helvetica", "B", 7.5)
            self.set_text_color(40, 40, 40)
            self.set_fill_color(248, 248, 248)
            self.cell(col_widths[0], 15, f"{aula_lbl}\n{horario_lbl}", border=1, align="C", fill=True)

            for idx_d, dia in enumerate(DIAS_SEMANA):
                x_curr = self.get_x()
                y_curr = self.get_y()

                if (aulas_publicadas and (dia,aula_lbl) not in aulas_publicadas) or (not aulas_publicadas and aula_lbl == "6ª Aula" and dia not in dias_6):
                    self.set_fill_color(235, 235, 235)
                    self.set_text_color(130, 130, 130)
                    self.set_font("Helvetica", "I", 7.5)
                    self.cell(col_widths[idx_d + 1], 15, "Saída", border=1, align="C", fill=True)
                else:
                    celula_disc = "---"
                    celula_prof = ""
                    if not grade_df.empty:
                        filtro = grade_df[
                            (grade_df["Turma"] == turma_nome) &
                            (grade_df["Dia"] == dia) &
                            (grade_df["Aula"] == aula_lbl)
                        ]
                        if not filtro.empty:
                            celula_disc = str(filtro.iloc[0]["Disciplina"])
                            celula_prof = str(filtro.iloc[0]["Professor"])[:16]

                    self.rect(x_curr, y_curr, col_widths[idx_d + 1], 15)
                    self.set_xy(x_curr, y_curr + 2)
                    self.set_font("Helvetica", "B", 9)
                    self.set_text_color(*self.c_prim)
                    self.cell(col_widths[idx_d + 1], 5, celula_disc, align="C")

                    self.set_xy(x_curr, y_curr + 8)
                    self.set_font("Helvetica", "", 7)
                    self.set_text_color(60, 60, 60)
                    self.cell(col_widths[idx_d + 1], 5, celula_prof, align="C")
                    self.set_xy(x_curr + col_widths[idx_d + 1], y_curr)
            self.ln(15)

def gerar_pdf_salas_bytes(salas_selecionadas):
    pdf = PDFPortaSala(identidade_efetiva(st.session_state.brand))
    turmas_df = st.session_state.turmas_df
    grade_df = st.session_state.grade_gerada_df

    for sala in salas_selecionadas:
        pdf.add_page()
        pdf.desenhar_cabecalho_institucional(sala)

        t_manha = turmas_df[(turmas_df["Sala"] == sala) & (turmas_df["Turno"] == "Manhã")]
        row_m = t_manha.iloc[0] if not t_manha.empty else None

        t_tarde = turmas_df[(turmas_df["Sala"] == sala) & (turmas_df["Turno"] == "Tarde")]
        row_t = t_tarde.iloc[0] if not t_tarde.empty else None

        pdf.desenhar_bloco_turno(35, "Turno Matutino (Manhã)", row_m, grade_df)
        pdf.set_draw_color(180, 180, 180)
        pdf.line(10, 152, 200, 152)
        pdf.desenhar_bloco_turno(158, "Turno Vespertino (Tarde)", row_t, grade_df)

        pdf.set_xy(10, 282)
        pdf.set_font("Helvetica", "I", 7.5)
        pdf.set_text_color(110, 110, 110)
        pdf.cell(190, 5, f"Documento gerado em {datetime.now().strftime('%d/%m/%Y %H:%M')} • Quadro Oficial de Porta de Sala", align="R")

    return bytes(pdf.output())

# ==============================================================================
# 5. CABEÇALHO PRINCIPAL E NAVEGAÇÃO LATERAL (7 MÓDULOS)
# ==============================================================================
col_logo, col_title = st.columns([1.5, 5.5])
with col_logo:
    if st.session_state.brand["logo_bytes"]:
        st.image(st.session_state.brand["logo_bytes"], use_container_width=True)
    else:
        st.markdown(f"<div style='background:{b['cor_primaria']};color:{b['cor_destaque']};padding:18px;border-radius:10px;text-align:center;font-weight:bold;font-size:1.3rem;'>LOGO</div>", unsafe_allow_html=True)

with col_title:
    st.markdown(f"""
    <div class="header-box">
        <h1>{html.escape(b['escola_nome'] or 'Sistema de Horários Escolares')}</h1>
        <p>{html.escape(b['subtitulo'] or 'Planejamento pedagógico integrado')}</p>
    </div>
    """, unsafe_allow_html=True)

unidade_selecionada=None
ambiente_selecionado=None
em_preparacao=False
with st.sidebar:
    if api_config():
        try:
            unidades_menu,_=consultar_cadastro_unidades()
            if unidades_menu:
                ids_menu=[u["id"] for u in unidades_menu]
                padrao_menu=next((i for i,u in enumerate(unidades_menu) if u["situacao"]=="operacional"),0)
                if st.session_state.get("_unidade_selecao") not in ids_menu:
                    st.session_state.pop("_unidade_selecao",None)
                unidade_id=st.selectbox("Unidade",ids_menu,index=padrao_menu,format_func=lambda k:next(u["apelido"]+(" — preparação" if u["situacao"]=="planejada" else "") for u in unidades_menu if u["id"]==k),key="_unidade_selecao")
                unidade_selecionada=next(u for u in unidades_menu if u["id"]==unidade_id)
                ambiente_selecionado=consultar_ambiente_unidade(unidade_id)
                em_preparacao=unidade_selecionada["situacao"]!="operacional"
                if em_preparacao!=(ambiente_selecionado["origem"]=="independente"):
                    raise ValueError("Origem do ambiente incompatível")
                st.caption(unidade_selecionada["nome"])
                if em_preparacao:
                    st.caption("Ambiente independente • em preparação")
            else:
                em_preparacao=True
                st.info("Cadastre a primeira unidade.")
        except Exception:
            st.error("Não foi possível identificar a unidade com segurança.")
            st.stop()
        if hasattr(st,"fragment"):
            st.fragment(run_every=30)(painel_presenca)()
        else:
            painel_presenca()
    edicao_liberada=not api_config() or bool(st.session_state.get("_edicao_ativa"))
    st.markdown("### Navegação")
    categorias={
        "Início":["Painel geral"],
        "Cadastros":["Importação de cadastros","Calendário acadêmico","Turmas e salas físicas","Cadastro institucional de docentes","Professores e carga horária","Distribuição docente","Regras e disponibilidade"],
        "Grade regular":["Análise da grade histórica","Aulas compartilhadas","Geração da grade regular","Fixação e movimentação de aulas","Proteção de turnos e turmas"],
        "Atividades e unidades":["Acompanhamentos pedagógicos","Escolinhas culturais e esportivas","Outras unidades"],
        "Substituições":["Disponibilidade para substituições","Controle de substituições","Relatórios de substituições"],
        "Consultas e relatórios":["Consulta de horários","Diagnóstico de conflitos","Validação integrada","Impressão e relatórios"],
        "Administração":["Unidades e coordenadores","Identidade visual","Histórico de versões"],
    }
    if not edicao_liberada:
        permitidos={"Painel geral","Consulta de horários","Validação integrada","Impressão e relatórios","Relatórios de substituições"}
        categorias={c:[m for m in itens if m in permitidos] for c,itens in categorias.items()}
        categorias={c:itens for c,itens in categorias.items() if itens}
    if em_preparacao:
        categorias={"Início":["Preparação da unidade"]}
        if edicao_liberada and unidade_selecionada:
            categorias["Cadastros"]=["Calendário acadêmico","Horários e duração das aulas","Cadastro institucional de docentes"]
        if edicao_liberada and st.session_state.get("_papel_workspace")=="admin":
            categorias["Administração"]=["Unidades e coordenadores"]
    anterior=st.session_state.get("modulo_atual")
    nomes_categorias=list(categorias)
    categoria_padrao=next((c for c,itens in categorias.items() if anterior in itens),nomes_categorias[0])
    sufixo=("edicao" if edicao_liberada else "consulta")+"_"+str((unidade_selecionada or {}).get("id","local"))
    categoria=st.selectbox("Categoria",nomes_categorias,index=nomes_categorias.index(categoria_padrao),key="nav_categoria_"+sufixo)
    modulos=categorias[categoria]
    if len(modulos)==1:
        modulo=modulos[0]
    else:
        modulo=st.radio("Funcionalidade",modulos,index=modulos.index(anterior) if anterior in modulos else 0,key="nav_modulo_"+sufixo+"_"+categoria)
    st.session_state["modulo_atual"]=modulo
    st.caption(categoria+" / "+modulo)
    st.divider()
    if em_preparacao:
        if ambiente_selecionado and st.session_state.get("_papel_workspace") in ("admin","editor"):
            st.download_button("Baixar backup desta unidade em preparação",json.dumps(ambiente_selecionado,ensure_ascii=False,indent=2).encode("utf-8"),file_name="preparacao_"+ambiente_selecionado["unidade_id"]+".json",mime="application/json")
        st.caption("A restauração do backup da Sede não está disponível neste ambiente.")
    else:
        with st.expander("Backup e restauração",expanded=False):
            st.caption("Backup de segurança: contém também as duas logomarcas.")
            st.markdown("""<style>
            .st-key-backup_baixar button {background:#235C70 !important;color:#fff !important;border-color:#235C70 !important;}
            .st-key-backup_restaurar button:not(:disabled) {background:#B45309 !important;color:#fff !important;border-color:#B45309 !important;}
            .st-key-backup_gravar button {background:#15803D !important;color:#fff !important;border-color:#15803D !important;}
            </style>""", unsafe_allow_html=True)
            if not api_config():
                st.warning("Os dados ficam nesta sessão. Baixe um backup antes de fechar ou atualizar.")
            st.download_button(
                label="⬇️ Baixar backup (.json)",
                data=serializar_estado_json().encode("utf-8"),
                file_name=f"backup_horarios_{datetime.now().strftime('%Y%m%d_%H%M')}.json",
                mime="application/json",
                use_container_width=True, key="backup_baixar",disabled=api_config() and st.session_state.get("_papel_workspace")=="leitor"
            )
            st.divider()
            arq_backup = st.file_uploader("Restaurar backup (.json)", type=["json"], key="up_backup_json",disabled=not edicao_liberada) if edicao_liberada else None
            if arq_backup is not None:
                st.caption("A restauração substitui os cadastros presentes no arquivo. Baixe o estado atual antes de confirmar.")
                confirmar = st.checkbox("Confirmo a substituição dos dados", key="backup_confirmar")
                if st.button("Confirmar restauração", disabled=not confirmar, use_container_width=True, key="backup_restaurar"):
                    anterior = serializar_estado_json()
                    try:
                        restaurar_estado_json(arq_backup.getvalue().decode("utf-8"))
                    except Exception:
                        restaurar_estado_json(anterior)
                        st.error("Arquivo inválido. O estado anterior foi restaurado.")
                    else:
                        ok, msg = salvar_em_disco()
                        if ok:
                            st.session_state["_aviso_backup"] = "Backup restaurado. " + msg
                            st.rerun()
                        else:
                            restaurar_estado_json(anterior)
                            st.error("Restauração não confirmada no banco. Estado anterior mantido na sessão.")
        if st.session_state.get("_aviso_backup"):
            st.success(st.session_state.pop("_aviso_backup"))
        if api_config():
            st.divider()
            if st.button("Salvar tudo no banco", use_container_width=True, key="backup_gravar",disabled=not edicao_liberada):
                ok, msg = salvar_em_disco()
                if ok:
                    st.success(msg)
            ultima = st.session_state.get("_ultima_gravacao")
            if ultima:
                try:
                    hora = pd.Timestamp(ultima).tz_convert("America/Sao_Paulo").strftime("%d/%m/%Y às %H:%M:%S")
                    st.caption("Última gravação confirmada: " + hora + " (Brasília)")
                except Exception:
                    st.caption("Última gravação: " + str(ultima))
            if st.session_state.get("_rev", 0) > 0 and serializar_estado_json() == st.session_state.get("_saved_state"):
                st.success("Dados sincronizados")
            else:
                st.warning("Gravação pendente de confirmação.")
    st.divider()
    st.caption("Licença: "+str(st.session_state.get("_licenca_situacao","Ambiente temporário")))
    # O relógio único continua ativo no motor, sem ocupar espaço no menu.

# ==============================================================================
# MÓDULO 1: IDENTIDADE VISUAL (WHITE LABEL)
# ==============================================================================
if modulo == "Preparação da unidade":
    st.title(unidade_selecionada["nome"] if unidade_selecionada else "Preparação institucional")
    if ambiente_selecionado:
        dados=ambiente_selecionado["dados"] or {}
        st.success("Ambiente independente provisionado automaticamente.")
        st.caption("Revisão da preparação: "+str(ambiente_selecionado["revisao"]))
        st.metric("Eventos de calendário",len(dados.get("calendario_df",[])))
        st.info("Disponível nesta etapa: upload do calendário, configuração de horários e duração das aulas, cadastro de coordenadores e vinculação de docentes do cadastro institucional. Turmas, grades e substituições ainda aguardam integração e ativação da licença.")
        st.caption("Nenhum cadastro ou aula da unidade principal foi copiado.")
    else:
        st.info("Inicie a edição e use Administração / Unidades e coordenadores para cadastrar uma unidade.")

elif modulo == "Painel geral":
    st.title("Visão geral")
    st.caption("Ambiente institucional conectado" if api_config() else "Ambiente temporário • não inserir dados pessoais reais.")
    c = st.columns(4)
    c[0].metric("Turmas", len(st.session_state.turmas_df))
    c[1].metric("Professores", len(st.session_state.professores_df))
    c[2].metric("Salas", st.session_state.turmas_df["Sala"].nunique())
    c[3].metric("Atividades", len(st.session_state.plantoes_df)+len(st.session_state.escolinhas_df))
    st.subheader("Preparação da grade")
    for nome, chave in [("Turmas e salas", "turmas_df"), ("Corpo docente", "professores_df"), ("Matriz curricular", "matriz_df")]:
        st.write(nome + (" — preenchido" if not st.session_state[chave].empty else " — pendente"))
    st.info("Configure os cadastros pelo menu lateral. A geração da grade é manual. " + ("Os dados são gravados no banco institucional." if api_config() else "Os dados ainda são temporários."))
    st.subheader("Grade atual")
    if st.session_state.grade_gerada_df.empty:
        st.caption("Nenhuma grade gerada nesta sessão.")
    else:
        st.dataframe(st.session_state.grade_gerada_df, hide_index=True)

elif modulo == "Horários e duração das aulas":
    st.title("Horários e duração das aulas")
    st.caption("Configure os tempos de cada segmento e turno. Nenhum horário é presumido ou copiado da unidade principal.")
    if not em_preparacao or not ambiente_selecionado or not unidade_selecionada:
        st.info("Para a unidade operacional, use Regras e disponibilidade.")
    else:
        dados=dict(ambiente_selecionado["dados"])
        config=dict(dados.get("horarios_segmentos",{}))
        uid=unidade_selecionada["id"]
        rev=int(ambiente_selecionado["revisao"])
        st.caption(unidade_selecionada["nome"])
        if config:
            linhas=[{"Segmento e turno":seg,"Minutos por aula":time_to_min(tempos[0]["fim"])-time_to_min(tempos[0]["inicio"]),"Tempos":len(tempos),"Entrada":tempos[0]["inicio"],"Saída":tempos[-1]["fim"]} for seg,tempos in sorted(config.items())]
            st.dataframe(pd.DataFrame(linhas),hide_index=True,use_container_width=True)
        else:
            st.info("Duração e horários ainda não informados.")
        segmentos=sorted({x.rsplit(" ",1)[0] for x in config}|{"Educação Infantil","Fund I","Fund II","Médio"})
        seg=st.selectbox("Segmento",segmentos+["Outro (personalizar)"],key="prep_seg_"+uid)
        if seg=="Outro (personalizar)":
            seg=st.text_input("Nome do segmento",max_chars=85,key="prep_outro_"+uid).strip()
        turno=st.selectbox("Turno",["Manhã","Tarde"],key="prep_turno_"+uid)
        chave=seg+" "+turno
        anterior=config.get(chave,[])
        k=uid+"_"+str(rev)+"_"+chave
        dur=st.number_input("Duração da hora-aula (minutos)",min_value=1,max_value=180,value=(time_to_min(anterior[0]["fim"])-time_to_min(anterior[0]["inicio"])) if anterior else None,step=1,key="prep_dur_"+k)
        inicio=st.text_input("Início da primeira aula (HH:MM)",value=anterior[0]["inicio"] if anterior else "",key="prep_inicio_"+k)
        qtd=st.number_input("Quantidade de tempos por dia",min_value=1,max_value=12,value=len(anterior) if anterior else None,step=1,key="prep_qtd_"+k)
        pausas={}
        if qtd:
            for i in range(1,int(qtd)):
                pausa=time_to_min(anterior[i]["inicio"])-time_to_min(anterior[i-1]["fim"]) if i<len(anterior) else 0
                v=st.number_input(f"Intervalo após a {i}ª aula (minutos)",min_value=0,max_value=180,value=pausa,step=1,key="prep_pausa_"+k+"_"+str(i))
                pausas[i]=int(v)
        tempos=None
        if seg and dur and qtd and inicio:
            try:
                tempos=montar_tempos_aula(inicio,int(dur),int(qtd),pausas)
                st.dataframe(pd.DataFrame(tempos),hide_index=True,use_container_width=True)
                st.caption("Confira os horários antes de confirmar. O motor desta unidade ainda não está ativado.")
            except ValueError as e:
                st.error(str(e))
        if st.button("Salvar horários desta unidade",disabled=tempos is None,type="primary",key="prep_salvar_"+k):
            try:
                inst=st.session_state["_workspace_loaded"]
                token=token_atual()
                if not st.session_state.get("_edicao_ativa") or not renovar_edicao(inst,token,"Horários e duração das aulas"):
                    raise ValueError("Reserve a edição antes de salvar.")
                config[chave]=tempos
                dados["horarios_segmentos"]=config
                linhas=api_request("/rest/v1/ambientes_unidades?instituicao_id=eq."+inst+"&unidade_id=eq."+uid+"&revisao=eq."+str(rev),"PATCH",{"dados":dados,"revisao":rev+1},token,"return=representation")
                if not linhas or linhas[0]["revisao"]!=rev+1:
                    raise ValueError("Gravação não confirmada. Atualize a página.")
                st.rerun()
            except Exception as e:
                st.error(str(e))

elif modulo == "Cadastro institucional de docentes":
    st.title("Cadastro institucional de docentes")
    st.caption("Um identificador permanente por professor. Vincule o mesmo cadastro a várias unidades, sem duplicar a pessoa. O código interno é opcional e permite distinguir homônimos.")
    if not api_config():
        st.info("Conecte-se ao banco institucional para usar esta funcionalidade.")
    else:
        try:
            docentes,vinculos=consultar_docentes_institucionais()
            unidades,_=consultar_cadastro_unidades()
            inst=st.session_state["_workspace_loaded"]
            token=token_atual()
            admin=st.session_state.get("_papel_workspace")=="admin" and edicao_liberada
            unidade=unidade_selecionada
            quadro=quadro_vinculos_docentes(docentes,vinculos,unidades)
            ativos={d["id"] for d in docentes if d["ativo"]}
            contagens={}
            for v in vinculos:
                if v["ativo"] and v["docente_id"] in ativos:
                    contagens.setdefault(v["docente_id"],set()).add(v["unidade_id"])
            c=st.columns(3)
            c[0].metric("Docentes institucionais",len(docentes))
            c[1].metric("Vínculos ativos nesta unidade",sum(v["ativo"] and v["docente_id"] in ativos and unidade is not None and v["unidade_id"]==unidade["id"] for v in vinculos))
            c[2].metric("Docentes em várias unidades",sum(len(us)>1 for us in contagens.values()))
            st.caption("O cadastro institucional ainda não substitui os nomes usados pelo motor da grade original. A ligação com a grade e o controle de conflitos entre unidades serão integrados na próxima etapa.")
            if unidade:
                st.subheader("Equipe — "+unidade["nome"])
                st.dataframe(quadro[quadro["Unidade"]==unidade["nome"]],hide_index=True,use_container_width=True)
            with st.expander("Todos os docentes e vínculos",expanded=False):
                lista=pd.DataFrame([{"Professor":d["nome"],"Código interno":d["codigo_interno"],"Ativo":d["ativo"],"Unidades vinculadas":len(contagens.get(d["id"],set()))} for d in docentes],columns=["Professor","Código interno","Ativo","Unidades vinculadas"])
                st.dataframe(lista,hide_index=True,use_container_width=True)
                st.dataframe(quadro,hide_index=True,use_container_width=True)
                st.download_button("Exportar cadastro e vínculos",gerar_excel_bytes({"Docentes":lista,"Vinculos":quadro}),file_name="docentes_institucionais.xlsx")
            if unidade and unidade["situacao"]=="operacional":
                legados=set(st.session_state.professores_df["Professor"].dropna().astype(str))
                mapeados={v["nome_legado"] for v in vinculos if v["unidade_id"]==unidade["id"] and v.get("nome_legado")}
                if legados!=mapeados:
                    st.warning("Há diferenças entre a grade anterior e o cadastro institucional. Não serão unificadas automaticamente.")
                    st.write("Na grade sem vínculo institucional: "+(", ".join(sorted(legados-mapeados)) or "nenhum"))
                    st.write("Vínculo histórico sem nome atual na grade: "+(", ".join(sorted(mapeados-legados)) or "nenhum"))
            if admin:
                rotulos={d["id"]:d["nome"]+(" | "+d["codigo_interno"] if d["codigo_interno"] else "")+(" (inativo)" if not d["ativo"] else "") for d in docentes}
                with st.expander("Cadastrar novo professor"):
                    nome=st.text_input("Nome completo",max_chars=180,key="doc_novo_nome")
                    codigo=st.text_input("Código interno opcional",max_chars=80,key="doc_novo_codigo")
                    semelhantes=sugerir_docentes([nome.strip()],[d["nome"] for d in docentes]) if nome.strip() else pd.DataFrame()
                    exatos=[d for d in docentes if normalizar_nome_docente(d["nome"])==normalizar_nome_docente(nome) and nome.strip()]
                    if exatos:
                        st.warning("Já existe nome igual ou equivalente. Use o cadastro existente, salvo homônimo confirmado com código distinto.")
                    elif not semelhantes.empty:
                        st.dataframe(semelhantes,hide_index=True,use_container_width=True)
                    confirma=st.checkbox("Conferi que se trata de uma pessoa ainda não cadastrada.",key="doc_confirma_novo")
                    if st.button("Criar professor",disabled=not nome.strip() or not confirma or bool(exatos and not codigo.strip()),key="doc_criar"):
                        linhas=api_request("/rest/v1/docentes_institucionais","POST",{"instituicao_id":inst,"nome":nome.strip(),"codigo_interno":codigo.strip()},token,"return=representation")
                        if linhas:
                            st.rerun()
                        else:
                            st.error("Cadastro não confirmado.")
                if docentes and unidade:
                    st.subheader("Vincular professor a esta unidade")
                    uid=unidade["id"]
                    existentes={v["docente_id"]:v for v in vinculos if v["unidade_id"]==uid}
                    ids=[d["id"] for d in docentes if d["ativo"] or d["id"] in existentes]
                    if ids:
                        did=st.selectbox("Professor",ids,format_func=lambda k:rotulos[k],key="doc_vinc_"+uid)
                        v=existentes.get(did)
                        with st.form("doc_vinc_form_"+uid+"_"+did):
                            seg=st.text_input("Segmentos ou áreas",v.get("segmento","") if v else "",max_chars=180)
                            turnos=["A definir","Manhã","Tarde","Ambos","Outro"]
                            turno=st.selectbox("Turno",turnos,index=turnos.index(v.get("turno","A definir") if v else "A definir"))
                            ativo=st.checkbox("Vínculo ativo",value=v["ativo"] if v else True,disabled=v is None)
                            if v and v.get("nome_legado"):
                                st.caption("Vínculo histórico: "+v["nome_legado"]+". A alteração não modifica a grade anterior.")
                            if st.form_submit_button("Salvar vínculo",type="primary"):
                                corpo={"segmento":seg.strip(),"turno":turno}
                                if v:
                                    corpo["ativo"]=ativo
                                    linhas=api_request("/rest/v1/docentes_unidades?instituicao_id=eq."+inst+"&unidade_id=eq."+uid+"&docente_id=eq."+did,"PATCH",corpo,token,"return=representation")
                                else:
                                    corpo.update(instituicao_id=inst,unidade_id=uid,docente_id=did)
                                    linhas=api_request("/rest/v1/docentes_unidades","POST",corpo,token,"return=representation")
                                if linhas:
                                    st.rerun()
                                else:
                                    st.error("Vínculo não confirmado.")
                if docentes:
                    with st.expander("Editar cadastro institucional"):
                        did=st.selectbox("Professor para editar",list(rotulos),format_func=lambda k:rotulos[k],key="doc_editar")
                        d=next(d for d in docentes if d["id"]==did)
                        with st.form("doc_editar_"+did):
                            nome=st.text_input("Nome",d["nome"],max_chars=180)
                            codigo=st.text_input("Código interno",d["codigo_interno"],max_chars=80)
                            ativo=st.checkbox("Ativo no cadastro institucional",value=d["ativo"])
                            st.caption("Não altera nomes nem carga horária da grade anterior. Os vínculos permanecem associados ao mesmo identificador.")
                            if st.form_submit_button("Salvar cadastro"):
                                if not nome.strip():
                                    st.error("Informe o nome.")
                                else:
                                    linhas=api_request("/rest/v1/docentes_institucionais?instituicao_id=eq."+inst+"&id=eq."+did,"PATCH",{"nome":nome.strip(),"codigo_interno":codigo.strip(),"ativo":ativo},token,"return=representation")
                                    if linhas:
                                        st.rerun()
                                    else:
                                        st.error("Alteração não confirmada.")
            else:
                st.caption("Somente administradores com edição reservada podem alterar o cadastro institucional.")
        except Exception:
            st.error("Não foi possível consultar ou gravar docentes. Confira a conexão, a autorização e possíveis duplicidades.")

elif modulo == "Unidades e coordenadores":
    st.title("Unidades e coordenadores")
    st.caption("Cadastros institucionais. O nome da unidade pode mudar sem alterar seu identificador. Unidades planejadas não têm grade ativa nem geram cobrança.")
    if not api_config():
        st.info("Conecte-se ao ambiente institucional para cadastrar unidades.")
    else:
        try:
            unidades,coordenadores=consultar_cadastro_unidades()
            inst=st.session_state["_workspace_loaded"]
            token=token_atual()
            admin=st.session_state.get("_papel_workspace")=="admin"
            ambientes=api_request("/rest/v1/ambientes_unidades?select=unidade_id,origem,revisao&instituicao_id=eq."+inst,token=token) or []
            provisionadas={a["unidade_id"]:a for a in ambientes}
            if unidades:
                for u in unidades:
                    st.markdown("#### "+u["nome"])
                    st.caption(u["apelido"]+" • "+("Grade operacional atual" if u["situacao"]=="operacional" else "Planejada — sem grade própria ativada"))
                    st.caption("Ambiente preparado automaticamente" if u["id"] in provisionadas else "Provisionamento não confirmado")
                    equipe=[c for c in coordenadores if c["unidade_id"]==u["id"]]
                    st.dataframe(pd.DataFrame([{"Coordenador":c["nome"],"Segmento":c["segmento"],"Turno":c["turno"],"Ativo":c["ativo"]} for c in equipe],columns=["Coordenador","Segmento","Turno","Ativo"]),hide_index=True,use_container_width=True)
                if admin:
                    uid=st.selectbox("Unidade para cadastrar ou editar",[u["id"] for u in unidades],format_func=lambda k:next(u["nome"] for u in unidades if u["id"]==k),key="unidade_cadastro")
                    u=next(u for u in unidades if u["id"]==uid)
                    with st.expander("Renomear unidade"):
                        with st.form("renomear_unidade_"+uid):
                            nome=st.text_input("Nome oficial",u["nome"],max_chars=180)
                            apelido=st.text_input("Nome abreviado",u["apelido"],max_chars=80)
                            if st.form_submit_button("Salvar nome"):
                                if not nome.strip() or not apelido.strip():
                                    st.error("Preencha ambos os nomes.")
                                else:
                                    linhas=api_request("/rest/v1/unidades_cadastro?id=eq."+uid+"&instituicao_id=eq."+inst,"PATCH",{"nome":nome.strip(),"apelido":apelido.strip()},token,"return=representation")
                                    if not linhas:
                                        st.error("Alteração não confirmada.")
                                    else:
                                        st.rerun()
                    equipe=[c for c in coordenadores if c["unidade_id"]==uid]
                    cid=st.selectbox("Coordenador",["novo"]+[c["id"] for c in equipe],format_func=lambda k:"Adicionar coordenador" if k=="novo" else next(c["nome"] for c in equipe if c["id"]==k),key="coord_cadastro_"+uid)
                    c=next((c for c in equipe if c["id"]==cid),{})
                    with st.form("coord_form_"+uid+"_"+cid):
                        nome=st.text_input("Nome do coordenador",c.get("nome",""),max_chars=180)
                        segmento=st.text_input("Segmento ou área de responsabilidade",c.get("segmento",""),max_chars=100)
                        turnos=["Ambos","Manhã","Tarde","Outro"]
                        turno=st.selectbox("Turno",turnos,index=turnos.index(c.get("turno","Ambos")))
                        ativo=st.checkbox("Coordenador ativo",value=c.get("ativo",True))
                        if st.form_submit_button("Salvar coordenador",type="primary"):
                            if not nome.strip():
                                st.error("Informe o nome.")
                            else:
                                corpo={"nome":nome.strip(),"segmento":segmento.strip(),"turno":turno,"ativo":ativo}
                                if cid=="novo":
                                    corpo.update(instituicao_id=inst,unidade_id=uid)
                                    linhas=api_request("/rest/v1/coordenadores_cadastro","POST",corpo,token,"return=representation")
                                else:
                                    linhas=api_request("/rest/v1/coordenadores_cadastro?id=eq."+cid+"&instituicao_id=eq."+inst,"PATCH",corpo,token,"return=representation")
                                if not linhas:
                                    st.error("Gravação não confirmada.")
                                else:
                                    st.rerun()
            if admin:
                with st.expander("Cadastrar nova unidade planejada"):
                    with st.form("nova_unidade_planejada",clear_on_submit=True):
                        nome=st.text_input("Nome oficial",max_chars=180)
                        apelido=st.text_input("Nome abreviado",max_chars=80)
                        st.caption("O ambiente vazio será criado automaticamente. Ativação de grade e ampliação da licença são etapas separadas.")
                        if st.form_submit_button("Cadastrar unidade"):
                            if not nome.strip() or not apelido.strip():
                                st.error("Preencha ambos os nomes.")
                            else:
                                linhas=api_request("/rest/v1/unidades_cadastro","POST",{"instituicao_id":inst,"nome":nome.strip(),"apelido":apelido.strip()},token,"return=representation")
                                if linhas:
                                    st.rerun()
                                else:
                                    st.error("Cadastro não confirmado.")
            else:
                st.caption("Somente administradores podem alterar este cadastro.")
            st.caption("O cadastro de coordenadores não cria contas, não concede acesso e não restringe permissões por unidade. O registro de autoria da gravação continua vinculado à conta autenticada.")
        except Exception:
            st.error("Não foi possível consultar ou gravar o cadastro. Confira a conexão, permissões e nomes duplicados.")

elif modulo == "Identidade visual":
    st.subheader("🎨 Configuração Institucional White Label")
    st.write("Personalize a logomarca, o cabeçalho e a paleta de 3 cores que serão aplicados em toda a plataforma e nos PDFs das portas das salas.")

    c1, c2 = st.columns([2, 1])
    with c1:
        novo_nome = st.text_input("Nome da Instituição / Unidade:", value=st.session_state.brand["escola_nome"])
        novo_sub = st.text_input("Subtítulo do Cabeçalho:", value=st.session_state.brand["subtitulo"])

        usar_paleta = st.checkbox("Usar paleta de cores da instituição", value=st.session_state.brand.get("usar_paleta", True))
        st.caption("Desmarque para usar a paleta padrão do sistema. As cores cadastradas serão preservadas.")
        cc1, cc2, cc3 = st.columns(3)
        with cc1:
            c_prim = st.color_picker("Cor Primária", value=st.session_state.brand["cor_primaria"], disabled=not usar_paleta)
        with cc2:
            c_sec = st.color_picker("Cor Secundária", value=st.session_state.brand["cor_secundaria"], disabled=not usar_paleta)
        with cc3:
            c_dest = st.color_picker("Cor Destaque", value=st.session_state.brand["cor_destaque"], disabled=not usar_paleta)

    with c2:
        logo_up = st.file_uploader("Logomarca da Escola (PNG ou JPG)", type=["png", "jpg", "jpeg", "webp"])
        if logo_up is not None:
            st.session_state.brand["logo_bytes"] = logo_up.read()
            st.image(st.session_state.brand["logo_bytes"], width=140, caption="Logomarca do site")
        logo_doc = st.file_uploader("Logomarca dos documentos", type=["png", "jpg", "jpeg", "webp"], key="logo_doc")
        if logo_doc is not None:
            st.session_state.brand["logo_documento_bytes"] = logo_doc.getvalue()
        if st.session_state.brand.get("logo_documento_bytes"):
            st.image(st.session_state.brand["logo_documento_bytes"], width=140, caption="Logomarca documental")

    if st.button("💾 Salvar Identidade Visual", type="primary"):
        st.session_state.brand["escola_nome"] = novo_nome
        st.session_state.brand["subtitulo"] = novo_sub
        st.session_state.brand["usar_paleta"] = usar_paleta
        st.session_state.brand["cor_primaria"] = c_prim
        st.session_state.brand["cor_secundaria"] = c_sec
        st.session_state.brand["cor_destaque"] = c_dest
        _, msg_s = salvar_em_disco()
        st.success(f"Identidade visual atualizada! ({msg_s})")
        st.rerun()

# ==============================================================================
# MÓDULO 2: TURMAS E SALAS FÍSICAS
# ==============================================================================
elif modulo == "Turmas e salas físicas":
    st.subheader("🏫 Estrutura de Turmas, Turnos e Salas Físicas")
    st.info("Configure turma, segmento, turno e sala. A coluna Dias_6_Aula é usada apenas no modo legado; com distribuição automática, o motor define as saídas pela matriz e pelos limites diários em Regras e disponibilidade.")

    turmas_editadas = st.data_editor(
        st.session_state.turmas_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "Segmento": st.column_config.SelectboxColumn("Segmento", options=list(horarios_configurados()), required=True),
            "Turno": st.column_config.SelectboxColumn("Turno", options=["Manhã", "Tarde"], required=True),
            "Sala": st.column_config.TextColumn("Sala Física", required=True),
        }
    )
    if st.button("💾 Salvar Estrutura de Turmas e Salas", type="primary"):
        st.session_state.turmas_df = turmas_editadas
        _, msg_s = salvar_em_disco()
        st.success(f"Turmas e salas físicas salvas! ({msg_s})")

    st.markdown("#### Mapa de Ocupação por Sala Física (Manhã x Tarde)")
    salas_unicas = sorted(st.session_state.turmas_df["Sala"].unique())
    mapa_salas = []
    for s in salas_unicas:
        m = st.session_state.turmas_df[(st.session_state.turmas_df["Sala"] == s) & (st.session_state.turmas_df["Turno"] == "Manhã")]["Turma"].tolist()
        t = st.session_state.turmas_df[(st.session_state.turmas_df["Sala"] == s) & (st.session_state.turmas_df["Turno"] == "Tarde")]["Turma"].tolist()
        mapa_salas.append({
            "Sala Física": s,
            "Turma Manhã": ", ".join(m) if m else "Livre",
            "Turma Tarde": ", ".join(t) if t else "Livre"
        })
    st.dataframe(pd.DataFrame(mapa_salas), use_container_width=True, hide_index=True)

# ==============================================================================
# MÓDULO 3: PROFESSORES E CARGA HORÁRIA
# ==============================================================================
elif modulo == "Distribuição docente":
    st.title("Distribuição docente")
    st.caption("Matriz curricular atual: consulte por série, turno, turma, disciplina ou professor. A referência histórica permanece intacta.")
    matriz = st.session_state.matriz_df
    turmas = st.session_state.turmas_df
    try:
        detalhe = consolidar_distribuicao(matriz,turmas)
    except (ValueError,KeyError) as e:
        st.error(str(e))
        st.stop()
    if detalhe.empty:
        st.info("Nenhum vínculo curricular cadastrado.")
    else:
        filtros = st.columns(2)
        recorte = detalhe.copy()
        for i,(campo,rotulo) in enumerate([("Serie","Série"),("Turno","Turno"),("Turma","Turma"),("Disciplina","Disciplina")]):
            with filtros[i%2]:
                opcoes = sorted(recorte[campo].dropna().astype(str).unique())
                selecionados = st.multiselect(rotulo,opcoes,key="dist_"+campo)
                if selecionados:
                    recorte = recorte[recorte[campo].isin(selecionados)]
        docentes = sorted({p for v in recorte["Professor"] for p in nomes_docentes(v)})
        selecionados = st.multiselect("Professor (inclusive em aulas compartilhadas)",docentes,key="dist_docentes")
        if selecionados:
            recorte = recorte[recorte["Professor"].map(lambda v:bool(set(nomes_docentes(v)) & set(selecionados)))]
        resumo = resumir_distribuicao(recorte)
        c = st.columns(3)
        c[0].metric("Turmas",recorte["Turma"].nunique())
        c[1].metric("Docentes",len({p for v in recorte["Professor"] for p in nomes_docentes(v)}))
        c[2].metric("Aulas por turma somadas",int(recorte["Aulas_Semana"].sum()))
        st.caption("Turma-tempos não equivalem à carga individual dos professores em aulas compartilhadas.")
        t1,t2,t3 = st.tabs(["Por série e turno","Por turma","Substituir professor"])
        exibicao = recorte.drop(columns="_vinculo").sort_values(["Serie","Turno","Turma","Disciplina","Professor"])
        with t1:
            st.dataframe(resumo,hide_index=True,use_container_width=True)
        with t2:
            st.dataframe(exibicao,hide_index=True,use_container_width=True)
        st.download_button("Baixar distribuição filtrada (.xlsx)",gerar_excel_bytes({"Por serie e turno":resumo,"Por turma":exibicao}),file_name="distribuicao_docente.xlsx",key="dist_download")
        with t3:
            st.caption("Selecione o docente e os vínculos a substituir. Se houver agrupamentos, a mudança será estendida às turmas que compartilham a aula. Não altera outros compromissos, cadastro pessoal, histórico ou grade já publicada.")
            lista_origem = sorted({p for v in recorte["Professor"] for p in nomes_docentes(v)})
            if lista_origem:
                origem = st.selectbox("Professor atual",lista_origem,key="dist_origem")
                lista_destino = sorted(set(st.session_state.professores_df["Professor"].dropna().astype(str))-{origem})
                if lista_destino:
                    destino = st.selectbox("Novo professor",lista_destino,key="dist_destino")
                    linhas = recorte[recorte["Professor"].map(lambda v:origem in nomes_docentes(v))].set_index("_vinculo")
                    ids = st.multiselect("Vínculos que deseja substituir",linhas.index.tolist(),format_func=lambda i:str(linhas.loc[i,"Turma"])+" | "+str(linhas.loc[i,"Disciplina"])+" | "+str(linhas.loc[i,"Professor"])+" | "+str(linhas.loc[i,"Aulas_Semana"])+" aulas",key="dist_vinculos")
                    if ids:
                        try:
                            nova_m,novo_g,novas_f,impacto = substituir_docente_vinculos(matriz,st.session_state.grupos_compartilhados_df,st.session_state.aulas_fixadas_df,turmas,st.session_state.professores_df,ids,origem,destino,int(st.session_state.regras["intervalo_min"]))
                            st.markdown("#### Prévia da substituição")
                            st.dataframe(impacto,hide_index=True,use_container_width=True)
                            if len(impacto)>len(ids):
                                st.warning("A seleção foi ampliada para preservar os agrupamentos.")
                            if impacto["Fixações transferidas"].sum():
                                st.warning("As fixações dos vínculos selecionados serão transferidas para o novo docente.")
                            chave = str(st.session_state.get("_rev",0))+"_"+origem+"_"+destino+"_"+"_".join(map(str,sorted(ids)))
                            confirmar = st.checkbox("Conferi todos os vínculos e autorizo a substituição exibida.",key="dist_conf_"+chave)
                            if st.button("Salvar substituição",type="primary",disabled=not confirmar,key="dist_salvar"):
                                anteriores=(st.session_state.matriz_df,st.session_state.grupos_compartilhados_df,st.session_state.aulas_fixadas_df)
                                st.session_state.matriz_df,st.session_state.grupos_compartilhados_df,st.session_state.aulas_fixadas_df=nova_m,novo_g,novas_f
                                ok,msg=salvar_em_disco()
                                if ok:
                                    st.session_state.pop("_previa_grade",None)
                                    st.session_state["_dist_aviso"]="Substituição registrada. Calcule uma nova prévia para verificar a viabilidade dos horários."
                                    st.rerun()
                                else:
                                    st.session_state.matriz_df,st.session_state.grupos_compartilhados_df,st.session_state.aulas_fixadas_df=anteriores
                                    st.error("Substituição não gravada. Cadastros anteriores preservados.")
                        except (ValueError,KeyError,TypeError) as e:
                            st.error(str(e))
                else:
                    st.info("Cadastre outro professor antes de substituir.")
            else:
                st.info("Nenhum docente no filtro atual.")
        if st.session_state.get("_dist_aviso"):
            st.success(st.session_state.pop("_dist_aviso"))

elif modulo == "Professores e carga horária":
    st.subheader("👩‍🏫 Corpo Docente, Bloqueios e Carga Horária Consolidada")

    tab_cad, tab_carga = st.tabs(["Cadastro e Bloqueios de Turno", "Resumo Total (Regular + Plantões + Escolinhas)"])

    with tab_cad:
        st.write("Configure bloqueios de turno ou limite máximo de aulas diárias por professor.")
        profs_editados = st.data_editor(
            st.session_state.professores_df,
            num_rows="dynamic",
            use_container_width=True
        )
        if st.button("💾 Salvar Cadastro de Professores", type="primary"):
            st.session_state.professores_df = profs_editados
            _, msg_s = salvar_em_disco()
            st.success(f"Cadastro docente atualizado! ({msg_s})")

    with tab_carga:
        df_carga = calcular_carga_total_professores()
        st.caption("Vínculos compartilhados são exibidos separadamente e não somados à carga parcial: o total real depende dos agrupamentos e horários. Consulte a carga observada na análise histórica.")
        st.dataframe(df_carga, use_container_width=True, hide_index=True)
        ec1, ec2 = st.columns(2)
        with ec1:
            st.download_button(
                "📊 Baixar Carga Docente (.xlsx)",
                data=gerar_excel_bytes({"Carga_Professores": df_carga}),
                file_name=f"Carga_Professores_{datetime.now().strftime('%Y%m%d')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        with ec2:
            st.download_button(
                "📄 Baixar Carga Docente (.pdf)",
                data=gerar_pdf_tabela_bytes("Carga Horaria Consolidada dos Professores", df_carga),
                file_name=f"Carga_Professores_{datetime.now().strftime('%Y%m%d')}.pdf",
                mime="application/pdf"
            )

# ==============================================================================
# MÓDULO 4: PLANTÕES PEDAGÓGICOS
# ==============================================================================
elif modulo == "Disponibilidade para substituições":
    st.title("Disponibilidade para substituições")
    st.caption("Disponibilidade expressamente declarada para cobrir ausências. Não altera os bloqueios ou a carga regular. Horário livre sozinho não significa disponibilidade.")
    profs=st.session_state.professores_df
    df=st.session_state.disponibilidade_substituicoes_df
    editado=st.data_editor(df,num_rows="dynamic",hide_index=True,use_container_width=True,key="disp_sub_"+str(st.session_state.get("_rev",0)),column_config={
        "Professor":st.column_config.SelectboxColumn(options=sorted(profs.Professor.tolist()),required=True),
        "Dia":st.column_config.SelectboxColumn(options=DIAS_SEMANA,required=True),
        "Inicio":st.column_config.TextColumn("Início (HH:MM)",required=True),
        "Fim":st.column_config.TextColumn("Fim (HH:MM)",required=True),
        "Valido_De":st.column_config.TextColumn("Válido de (AAAA-MM-DD)",required=True),
        "Valido_Ate":st.column_config.TextColumn("Válido até (AAAA-MM-DD)",required=True)})
    if st.button("Salvar disponibilidades de substituição",type="primary"):
        try:
            validado=validar_disponibilidade_substituicoes(editado,profs)
            if salvar_cadastro_substituicao("disponibilidade_substituicoes_df",validado):
                st.success("Disponibilidades gravadas.")
                st.rerun()
        except (ValueError,TypeError,KeyError) as e:
            st.error(str(e))
    st.download_button("Baixar disponibilidades",gerar_excel_bytes({"Disponibilidade":df}),file_name="disponibilidade_substituicoes.xlsx")

elif modulo == "Controle de substituições":
    st.title("Controle de substituições")
    st.caption("Uma cobertura datada, sem alterar a grade semanal. O responsável é a conta autenticada que confirma o registro.")
    st.warning("Nesta versão, a cobertura é da unidade atualmente cadastrada. Apenas compromissos aprovados e cadastrados são cruzados. Confira atividades pendentes, deslocamentos e a autorização pedagógica.")
    grade=st.session_state.grade_gerada_df
    registros=st.session_state.substituicoes_df
    responsavel,uid=identidade_responsavel_substituicao()
    unidade_atual=None
    equipe=[]
    try:
        unidades,coordenadores=consultar_cadastro_unidades()
        unidade_atual=next((u for u in unidades if u["situacao"]=="operacional"),None)
        equipe=[c for c in coordenadores if unidade_atual and c["unidade_id"]==unidade_atual["id"] and c["ativo"]]
    except Exception:
        st.warning("Cadastro de unidades e coordenadores indisponível.")
    coordenador=None
    if unidade_atual:
        st.caption("Unidade: "+unidade_atual["nome"])
        if equipe:
            cid=st.selectbox("Coordenador responsável pela cobertura",[""]+[c["id"] for c in equipe],format_func=lambda v:"Selecione o coordenador" if not v else next(c["nome"] for c in equipe if c["id"]==v),key="sub_coordenador")
            coordenador=next((c for c in equipe if c["id"]==cid),None)
        else:
            st.warning("Cadastre um coordenador ativo nesta unidade antes de confirmar substituições.")
    elif api_config():
        st.warning("Unidade operacional ainda não identificada. Não será possível confirmar coberturas.")
    if grade.empty:
        st.info("Publique a grade regular antes de registrar substituições. Nenhuma cobertura será registrada sobre referência histórica ou prévia.")
    else:
        data=st.date_input("Data da ausência",value=pd.Timestamp.now(tz="America/Sao_Paulo").date(),key="sub_data")
        dia=DIAS_SEMANA[data.weekday()] if data.weekday()<5 else ""
        suspensas={pd.Timestamp(d).date() for d in datas_suspensas(st.session_state.calendario_df)}
        periodo=st.session_state.periodo_letivo
        fora_periodo=bool(periodo.get("inicio") and data.isoformat()<periodo["inicio"] or periodo.get("fim") and data.isoformat()>periodo["fim"])
        if not dia or data in suspensas or fora_periodo:
            st.warning("Data sem aulas regulares ou fora do período letivo conforme calendário cadastrado.")
        else:
            aulas=grade[grade.Dia==dia].reset_index(drop=True)
            if not aulas.empty:
                titulares=sorted({p for valor in aulas.Professor for p in nomes_docentes(valor)})
                titular=st.selectbox("Professor ausente",titulares,key="sub_titular")
                aulas=aulas[aulas.Professor.map(lambda valor:titular in nomes_docentes(valor))].reset_index(drop=True)
                st.caption(f"{len(aulas)} aula(s) do professor nesta data. Selecione uma turma para registrar a cobertura.")
                st.dataframe(aulas[["Turma","Turno","Horario","Disciplina"]],hide_index=True,use_container_width=True)
                turma=st.selectbox("Turma",sorted(aulas.Turma.unique()),key="sub_turma_"+titular)
                aulas=aulas[aulas.Turma==turma].reset_index(drop=True)
                j=st.selectbox("Aula a cobrir",list(aulas.index),format_func=lambda i:str(aulas.loc[i,"Horario"])+" | "+str(aulas.loc[i,"Disciplina"]),key="sub_aula_"+titular+"_"+turma)
                aula=aulas.loc[j].to_dict()
                try:
                    eventos,erros=eventos_compartilhados_integracao(grade,pd.concat([st.session_state.coordenacao_df,st.session_state.coordenacao_gerada_df],ignore_index=True),st.session_state.plantoes_publicados_df,st.session_state.escolinhas_publicadas_df,st.session_state.compromissos_externos_df,st.session_state.professores_df.set_index("Professor"),st.session_state.turmas_df)
                    if erros:
                        st.error("Existem compromissos aprovados inválidos. Corrija-os antes de consultar substitutos.")
                    else:
                        candidatos=candidatos_substituicao(data,aula,grade,st.session_state.professores_df,st.session_state.matriz_df,st.session_state.disponibilidade_substituicoes_df,registros,eventos,st.session_state.disponibilidade_df,int(st.session_state.regras["intervalo_min"]))
                        if candidatos.empty:
                            st.info("Nenhum professor com disponibilidade declarada e sem conflito nos dados cadastrados. Não há cobertura automática.")
                        else:
                            st.dataframe(candidatos,hide_index=True,use_container_width=True)
                            p=st.selectbox("Professor substituto",candidatos.Professor.tolist(),key="sub_prof")
                            mesma=candidatos.loc[candidatos.Professor==p,"Experiência na matriz"].iloc[0]=="Mesma disciplina"
                            tipo=st.radio("Tipo de cobertura",["Aula da disciplina","Atividade supervisionada"] if mesma else ["Atividade supervisionada"],key="sub_tipo")
                            motivo=st.selectbox("Motivo administrativo",["Ausência","Licença","Formação","Compromisso institucional","Outro"],key="sub_motivo")
                            st.caption("Não registre diagnóstico, CID ou informação médica. A atuação na matriz não comprova habilitação profissional.")
                            confirmar=st.checkbox("Confirmei a disponibilidade com o professor, sua habilitação quando necessária e os demais compromissos.",key="sub_confirma_"+str(data)+"_"+titular+"_"+turma+"_"+aula["Horario"]+"_"+p+"_"+str((coordenador or {}).get("id","")))
                            if st.button("Confirmar substituição",disabled=not confirmar or (api_config() and not coordenador),type="primary"):
                                a,b=ler_intervalo(*aula["Horario"].split(" - ",1))
                                agora=pd.Timestamp.now(tz="UTC").isoformat()
                                linha={"ID":str(uuid.uuid4()),"Data":data.isoformat(),"Turma":turma,"Segmento":aula["Segmento"],"Turno":aula["Turno"],"Sala":aula["Sala"],"Horario":aula["Horario"],"Disciplina":aula["Disciplina"],"Titular":aula["Professor"],"Substituto":p,"Tipo":tipo,"Minutos":b-a,"Minutos_Hora_Aula":b-a,"Motivo":motivo,"Status":"Confirmada","Responsavel":responsavel,"Responsavel_ID":uid,"Criado_Em":agora,"Atualizado_Em":agora,"Atualizado_Por":responsavel,"Revisao_Grade":st.session_state.get("_rev",0),"Unidade_ID":(unidade_atual or {}).get("id",""),"Unidade":(unidade_atual or {}).get("nome",""),"Coordenador_ID":(coordenador or {}).get("id",""),"Coordenador":(coordenador or {}).get("nome","")}
                                if salvar_cadastro_substituicao("substituicoes_df",pd.concat([registros,pd.DataFrame([linha])],ignore_index=True)):
                                    st.session_state["_aviso_sub"]="Substituição confirmada. Grade regular preservada."
                                    st.rerun()
                except (ValueError,TypeError,KeyError) as e:
                    st.warning(str(e))
    if st.session_state.get("_aviso_sub"):
        st.success(st.session_state.pop("_aviso_sub"))
    st.subheader("Minhas substituições")
    minhas=registros[registros.Responsavel_ID==uid]
    if st.session_state.get("_papel_workspace")=="admin" and st.checkbox("Ver registros de todos os responsáveis",key="sub_todos"):
        minhas=registros
    st.dataframe(minhas.drop(columns=["Responsavel_ID"],errors="ignore"),hide_index=True,use_container_width=True)
    abertas=minhas[minhas.Status=="Confirmada"]
    if not abertas.empty:
        escolhido=st.selectbox("Registro para atualizar",abertas.ID.tolist(),format_func=lambda id: " | ".join(str(abertas.loc[abertas.ID==id,k].iloc[0]) for k in ("Data","Turma","Horario","Substituto")),key="sub_registro")
        op=st.radio("Atualizar situação",["Realizada","Cancelada"],key="sub_status")
        if st.button("Confirmar atualização",key="sub_atualizar"):
            linha=abertas[abertas.ID==escolhido].iloc[0]
            if op=="Realizada" and pd.Timestamp(linha["Data"]).date()>pd.Timestamp.now(tz="America/Sao_Paulo").date():
                st.error("Não marque como realizada uma cobertura futura.")
            else:
                novo=registros.copy()
                filtro=novo.ID==escolhido
                novo.loc[filtro,["Status","Atualizado_Em","Atualizado_Por"]]=[op,pd.Timestamp.now(tz="UTC").isoformat(),responsavel]
                if salvar_cadastro_substituicao("substituicoes_df",novo):
                    st.rerun()

elif modulo == "Relatórios de substituições":
    st.title("Relatórios de substituições")
    st.caption("Relatório nominal de todos os professores cadastrados na grade atual, inclusive zero substituições. Tempos confirmados não equivalem a horas realizadas ou valores de folha de pagamento.")
    df=st.session_state.substituicoes_df.copy()
    nome,uid=identidade_responsavel_substituicao()
    if st.session_state.get("_papel_workspace")!="admin":
        df=df[df.Responsavel_ID==uid]
    hoje=pd.Timestamp.now(tz="America/Sao_Paulo").date()
    a,b=st.columns(2)
    inicio=a.date_input("De",value=hoje.replace(day=1),key="sub_rel_de")
    fim=b.date_input("Até",value=hoje,key="sub_rel_ate")
    if inicio>fim:
        st.error("Período inválido.")
    else:
        df=df[(df.Data.astype(str)>=inicio.isoformat())&(df.Data.astype(str)<=fim.isoformat())]
        resp=st.selectbox("Responsável",["Todos"]+sorted(df.Responsavel.dropna().astype(str).unique()),key="sub_rel_resp")
        if resp!="Todos":
            df=df[df.Responsavel==resp]
        try:
            unidades,coordenadores=consultar_cadastro_unidades()
        except Exception:
            unidades,coordenadores=[],[]
        operacional=next((u for u in unidades if u["situacao"]=="operacional"),None)
        if operacional:
            st.caption("Corpo docente: "+operacional["nome"]+" (as demais unidades ainda não têm cadastro docente integrado).")
        opcoes={c["id"]:c["nome"] for c in coordenadores if operacional and c["unidade_id"]==operacional["id"]}
        for r in df.to_dict("records"):
            cid=texto_celula(r.get("Coordenador_ID"))
            if cid and cid not in opcoes:
                opcoes[cid]=texto_celula(r.get("Coordenador")) or "Coordenador anterior"
        filtro_coord=st.selectbox("Coordenador pedagógico",["Todos"]+list(opcoes),format_func=lambda k:"Todos" if k=="Todos" else opcoes[k],key="sub_rel_coord")
        if filtro_coord!="Todos":
            df=df[df.Coordenador_ID==filtro_coord]
        turnos=st.multiselect("Turnos",["Manhã","Tarde"],default=["Manhã","Tarde"],key="sub_rel_turno")
        df=df[df.Turno.isin(turnos)]
        status=st.multiselect("Situação",["Confirmada","Realizada","Cancelada"],default=["Confirmada","Realizada","Cancelada"],key="sub_rel_status")
        df=df[df.Status.isin(status)]
        realizadas=df[df.Status=="Realizada"]
        c=st.columns(3)
        c[0].metric("Confirmadas",int((df.Status=="Confirmada").sum()))
        c[1].metric("Realizadas",len(realizadas))
        c[2].metric("Minutos realizados",int(pd.to_numeric(realizadas.Minutos,errors="coerce").fillna(0).sum()))
        detalhe=df.drop(columns=["Responsavel_ID"],errors="ignore")
        resumo=resumo_substituicoes_docentes(st.session_state.professores_df,df)
        por_segmento=resumo_substituicoes_segmentos(st.session_state.professores_df,df)
        st.subheader("Todos os professores — horas-aula por segmento")
        st.caption("Cada aula realizada com a duração registrada equivale a uma hora-aula. O segmento é o da turma substituída. Os minutos são informativos. Nenhum cálculo financeiro é realizado.")
        if resumo["Conferir antes da folha"].sum()>0:
            st.warning("Há coberturas com duração divergente do registro original ou segmento não identificado. Confira antes de encaminhar à Contabilidade.")
        st.caption("Aulas próprias com cobertura ativa = aulas do titular com cobertura confirmada ou realizada. Realizadas = tempos assumidos como substituto.")
        st.dataframe(resumo,hide_index=True,use_container_width=True)
        st.subheader("Detalhamento das substituições")
        st.dataframe(detalhe.drop(columns=["Unidade_ID","Coordenador_ID"],errors="ignore"),hide_index=True,use_container_width=True)
        realizadas=realizadas.copy()
        realizadas["Segmento de pagamento"]=realizadas["Segmento"].map(segmento_remuneracao)
        por_coord=realizadas.groupby(["Coordenador","Substituto","Responsavel","Segmento de pagamento"],dropna=False).agg(Tempos=("ID","size"),Minutos=("Minutos","sum")).reset_index()
        with st.expander("Conferir por segmento e situação"):
            st.dataframe(por_segmento,hide_index=True,use_container_width=True)
        st.download_button("Baixar relatório do período (Excel)",gerar_excel_bytes({"Professores":resumo,"Por segmento":por_segmento,"Substituicoes":detalhe.drop(columns=["Unidade_ID","Coordenador_ID"],errors="ignore"),"Por coordenador":por_coord}),file_name=f"substituicoes_{inicio}_{fim}.xlsx")

elif modulo == "Acompanhamentos pedagógicos":
    st.title("Acompanhamento pedagógico")
    st.caption("Módulo independente. Planeje os atendimentos em contraturno sem mover aulas regulares.")
    if not st.session_state.plantoes_referencia_df.empty:
        with st.expander("Referência histórica — somente consulta"):
            st.dataframe(st.session_state.plantoes_referencia_df,hide_index=True,use_container_width=True)
            st.download_button("Baixar referência histórica",gerar_excel_bytes({"Historico":st.session_state.plantoes_referencia_df}),file_name="acompanhamentos_referencia.xlsx")
    oficiais=st.session_state.plantoes_publicados_df
    c=st.columns(2)
    c[0].metric("Atendimentos no rascunho",len(st.session_state.plantoes_df))
    c[1].metric("Atendimentos aprovados",len(oficiais))
    editados=st.data_editor(st.session_state.plantoes_df,num_rows="dynamic",use_container_width=True,hide_index=True,key="ap_editor_"+str(st.session_state.get("_rev",0)),column_config={
        "Dia":st.column_config.SelectboxColumn(options=DIAS_SEMANA),
        "Professor":st.column_config.SelectboxColumn(options=st.session_state.professores_df["Professor"].tolist()),
        "Turno_Origem":st.column_config.SelectboxColumn("Turno em que o aluno estuda",options=["Manhã","Tarde"]),
        "Fixar":st.column_config.CheckboxColumn("Manter dia, horário e sala",default=False)})
    if st.button("Salvar rascunho de acompanhamentos"):
        anterior=st.session_state.plantoes_df.copy()
        st.session_state.plantoes_df=editados.reset_index(drop=True)
        ok,msg=salvar_em_disco()
        if ok:
            st.session_state.pop("_previa_ap",None)
            st.success(msg)
        else:
            st.session_state.plantoes_df=anterior
    df=st.session_state.plantoes_df
    st.markdown("#### Gerar proposta independente")
    regular=st.session_state.grade_gerada_df
    sem_grade=regular.empty
    base=aplicar_conciliacao_grade(st.session_state.grade_historica_df,st.session_state.conciliacao_docentes) if sem_grade else regular
    if sem_grade:
        st.warning("Sem grade regular aprovada: a proposta é apenas simulação sobre a referência histórica. A publicação exige a grade regular.")
    coord=pd.concat([st.session_state.coordenacao_df,st.session_state.coordenacao_gerada_df],ignore_index=True)
    profs=st.session_state.professores_df.set_index("Professor")
    turmas=st.session_state.turmas_df
    esc=st.session_state.escolinhas_publicadas_df
    ext=st.session_state.compromissos_externos_df
    bloq=st.session_state.disponibilidade_df
    intervalo=int(st.session_state.regras["intervalo_min"])
    ref_salas=sorted({texto_celula(x) for x in df.get("Sala",[]) if texto_celula(x)})
    todas_salas=sorted(set(turmas["Sala"].dropna().astype(str)) | set(ref_salas))
    recuperada=recuperar_previa("acompanhamento")
    if api_config() and st.button("Atualizar rascunho salvo",key="atualizar_previa_ap"):
        recuperada=recuperar_previa("acompanhamento",forcar=True)
    padrao_salas=[x for x in recuperada.get("salas",[]) if x in todas_salas] if recuperada else ref_salas
    salas=st.multiselect("Salas autorizadas para o cálculo",todas_salas,default=padrao_salas,key="ap_salas")
    st.caption("Confira as salas selecionadas. A ocupação da grade regular é respeitada. Salve as alterações no rascunho antes de calcular.")
    preferir=st.checkbox("Preferir dias de aula regular do professor e reduzir intervalos ociosos",value=True,key="ap_proximidade")
    st.caption("Preferência flexível: preservação da referência tem prioridade no custo. Nenhuma regra obrigatória é inferida dos horários antigos.")
    with st.expander("Comparação de horários e parâmetros",expanded=True):
        try:
            quadros={}
            historica=st.session_state.grade_historica_df
            ref=st.session_state.plantoes_referencia_df
            if not historica.empty and not ref.empty:
                hist=comparar_regular_acompanhamento(historica,ref,turmas,historico=True)
                quadros["Histórico"]=hist
                reconhecidos=hist[hist["Docente na grade"]]
                st.markdown("**Padrões históricos observados**")
                c=st.columns(3)
                c[0].metric("Registros de referência",len(hist))
                c[1].metric("Docente identificado",len(reconhecidos))
                c[2].metric("Mesmo dia de aula",int((reconhecidos["Aulas no mesmo dia"]>0).sum()))
                st.caption("Comparação nominal com a grade histórica; registros por série, não sessões únicas. Divergências de nomes ou vínculos exigem revisão.")
                st.dataframe(hist,hide_index=True,use_container_width=True)
            if not base.empty and not df.empty:
                comp=comparar_regular_acompanhamento(base,df,turmas)
                quadros["Base atual"]=comp
                st.markdown("**Rascunho confrontado com a "+("referência regular conciliada" if sem_grade else "grade regular aprovada")+"**")
                st.dataframe(comp,hide_index=True,use_container_width=True)
            if quadros:
                st.download_button("Exportar comparação",gerar_excel_bytes(quadros),file_name="comparacao_regular_acompanhamentos.xlsx")
            else:
                st.info("Importe a grade e os acompanhamentos para analisar os padrões.")
        except (ValueError,TypeError,KeyError) as e:
            st.warning("Confira os dados da comparação: "+str(e))
    if st.button("Calcular acompanhamentos",type="primary",disabled=not salas or base.empty):
        with st.spinner("Calculando apenas os acompanhamentos..."):
            try:
                proposta,msg=gerar_acompanhamentos(df,base,coord,esc,ext,profs,turmas,bloq,salas,intervalo,preferir_proximidade=preferir)
                if proposta is None:
                    st.error(msg)
                else:
                    ok_r,msg_r=salvar_previa("acompanhamento",{"df":proposta,"msg":msg,"salas":list(salas),"preferir_proximidade":preferir})
                    if not ok_r:
                        st.warning(msg_r)
            except (ValueError,TypeError,KeyError) as e:
                st.error(str(e))
    previa=st.session_state.get("_previa_ap")
    if previa and not previa_compativel(previa,serializar_estado_json(),int(st.session_state.get("_rev",0) or 0)):
        status_previa(previa)
        st.warning("Prévia anterior preservada, mas os cadastros mudaram. Recalcule para aprovar.")
        st.download_button("Baixar proposta anterior",gerar_excel_bytes({"Proposta":previa["df"]}),file_name="acompanhamentos_previa_anterior.xlsx")
        if st.button("Descartar proposta anterior"):
            if descartar_previa("acompanhamento",previa):
                st.rerun()
            else:
                st.error("Descarte não confirmado.")
        previa=None
    if previa:
        status_previa(previa)
        st.caption("Salas utilizadas no cálculo: "+", ".join(previa.get("salas",[])))
        st.success(previa["msg"])
        st.dataframe(previa["df"],hide_index=True,use_container_width=True)
        comp_previa=comparar_regular_acompanhamento(base,previa["df"],turmas)
        st.caption("Preferência de proximidade aplicada: "+("Sim" if previa.get("preferir_proximidade",True) else "Não"))
        with st.expander("Conferência da proposta com a grade regular"):
            st.dataframe(comp_previa,hide_index=True,use_container_width=True)
        st.download_button("Baixar proposta de acompanhamentos",gerar_excel_bytes({"Proposta":previa["df"],"Comparação regular":comp_previa}),file_name="acompanhamentos_previa.xlsx")
        confirmar=st.checkbox("Revisei os professores, as salas e os atendimentos.",key="ap_aprovar_"+str(previa.get("geracao_id",id(previa))))
        if st.button("Aprovar acompanhamentos",disabled=sem_grade or not confirmar):
            autorizada,motivo=previa_publicavel(previa)
            if not autorizada:
                st.error(motivo)
                st.stop()
            anteriores=(st.session_state.plantoes_df,st.session_state.plantoes_publicados_df)
            st.session_state.plantoes_df=previa["df"].copy()
            st.session_state.plantoes_publicados_df=previa["df"].copy()
            ok,msg=salvar_em_disco()
            if ok:
                if not descartar_previa("acompanhamento",previa):
                    st.warning("Horário publicado, mas o rascunho não foi removido.")
                st.success(msg)
                st.rerun()
            else:
                st.session_state.plantoes_df,st.session_state.plantoes_publicados_df=anteriores
        if st.button("Descartar proposta de acompanhamento"):
            if descartar_previa("acompanhamento",previa):
                st.rerun()
            else:
                st.error("Descarte não confirmado.")
    if not oficiais.empty:
        st.markdown("#### Horário de acompanhamento aprovado")
        st.dataframe(oficiais,hide_index=True,use_container_width=True)
        st.download_button("Baixar horário aprovado",gerar_excel_bytes({"Acompanhamentos":oficiais}),file_name="acompanhamentos_aprovados.xlsx")

# ==============================================================================
# MÓDULO 5: ESCOLINHAS / OFICINAS E GOOGLE FORMS
# ==============================================================================
elif modulo == "Escolinhas culturais e esportivas":
    st.subheader("⚽ Escolinhas, Oficinas e Integração com Google Forms")
    st.caption("Módulo independente: cadastre os horários da direção como rascunho, confira conflitos e aprove somente os horários conferidos.")
    st.metric("Escolinhas aprovadas",len(st.session_state.escolinhas_publicadas_df))

    esc_editadas = st.data_editor(
        st.session_state.escolinhas_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "Unidade": st.column_config.TextColumn("Unidade", required=True),
            "Dia": st.column_config.SelectboxColumn("Dia", options=DIAS_SEMANA, required=True),
            "Duracao": st.column_config.SelectboxColumn("Duração", options=["50 min", "1h40"], required=True),
            "Professor": st.column_config.SelectboxColumn("Professor", options=st.session_state.professores_df["Professor"].tolist(), required=True),
        }
    )
    if st.button("Salvar rascunho de escolinhas",type="primary"):
        anterior=st.session_state.escolinhas_df.copy()
        st.session_state.escolinhas_df=esc_editadas.reset_index(drop=True)
        ok,msg=salvar_em_disco()
        if ok:
            st.success(msg)
        else:
            st.session_state.escolinhas_df=anterior
    st.markdown("#### Revisão antes da aprovação")
    esc=st.session_state.escolinhas_df
    regular=st.session_state.grade_gerada_df
    coord=pd.concat([st.session_state.coordenacao_df,st.session_state.coordenacao_gerada_df],ignore_index=True)
    if regular.empty:
        st.warning("A grade regular ainda não foi aprovada. É possível aprovar escolinhas independentemente; os compromissos aprovados serão considerados na próxima geração regular.")
    st.caption("Salve primeiro as alterações do rascunho. Professores sem nome, conflitos e códigos duplicados impedem a aprovação. Salas e deslocamentos não informados exigem conferência da direção.")
    erros=conflitos_integrados(regular,coord,st.session_state.plantoes_publicados_df,esc,st.session_state.compromissos_externos_df,st.session_state.professores_df.set_index("Professor"),st.session_state.turmas_df,st.session_state.disponibilidade_df,int(st.session_state.regras["intervalo_min"]))
    rel=erros[(erros["Modulo A"]=="Escolinha")|(erros["Modulo B"]=="Escolinha")]
    duplicados=esc["Codigo"].duplicated().any()
    if not rel.empty:
        st.dataframe(rel,hide_index=True,use_container_width=True)
    if duplicados:
        st.error("Existem códigos duplicados.")
    if not esc.empty and rel.empty and not duplicados:
        st.success("Nenhum conflito detectado no cadastro atual e nos compromissos disponíveis.")
    confirmar=st.checkbox("Revisei os horários e autorizo a aprovação das escolinhas.",key="esc_aprovar_"+str(st.session_state.get("_rev",0)))
    if st.button("Aprovar horários das escolinhas",disabled=esc.empty or not rel.empty or duplicados or not confirmar):
        anterior=st.session_state.escolinhas_publicadas_df.copy()
        st.session_state.escolinhas_publicadas_df=esc.copy()
        ok,msg=salvar_em_disco()
        if ok:
            st.success(msg)
            st.rerun()
        else:
            st.session_state.escolinhas_publicadas_df=anterior
    if not st.session_state.escolinhas_publicadas_df.empty:
        with st.expander("Horários aprovados"):
            st.dataframe(st.session_state.escolinhas_publicadas_df,hide_index=True,use_container_width=True)

    df_esc_det, df_modalidades = calcular_carga_modalidades(st.session_state.escolinhas_df)
    if not df_modalidades.empty:
        st.markdown("#### ⏱️ Carga Horária Semanal por Modalidade")
        st.dataframe(df_modalidades, use_container_width=True, hide_index=True)
        mx1, mx2 = st.columns(2)
        with mx1:
            st.download_button(
                "📊 Baixar Escolinhas e Modalidades (.xlsx)",
                data=gerar_excel_bytes({
                    "Carga_por_Modalidade": df_modalidades,
                    "Turmas_Escolinhas": df_esc_det
                }),
                file_name=f"Modalidades_Escolinhas_{datetime.now().strftime('%Y%m%d')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        with mx2:
            st.download_button(
                "📄 Baixar Carga por Modalidade (.pdf)",
                data=gerar_pdf_tabela_bytes("Carga Horaria Semanal por Modalidade", df_modalidades),
                file_name=f"Modalidades_Escolinhas_{datetime.now().strftime('%Y%m%d')}.pdf",
                mime="application/pdf"
            )

    st.divider()
    c_form, c_imp = st.columns(2)

    with c_form:
        st.markdown("#### 📋 Texto Pronto para Colar no Google Forms")
        st.caption("Somente as escolinhas aprovadas são incluídas nas opções do formulário.")
        linhas_forms = []
        for _, r in st.session_state.escolinhas_publicadas_df.iterrows():
            linhas_forms.append(
                f"[{r['Codigo']}] {r['Modalidade']} ({r['Unidade']}) - {r['Dia']} das {r['Inicio']} às {r['Fim']} | Prof. {r['Professor']} ({r['Publico']})"
            )
        texto_forms = "\n".join(linhas_forms)
        st.text_area("Opções formatadas:", value=texto_forms, height=180)

    with c_imp:
        st.markdown("#### 📥 Importar Planilha de Inscritos (CSV / XLSX)")
        st.caption("Suba a planilha de respostas exportada do Google Forms contendo a coluna com os códigos (ex: SD-DA01).")
        arq_inscritos = st.file_uploader("Selecionar planilha de respostas", type=["csv", "xlsx"])
        if arq_inscritos is not None:
            try:
                if arq_inscritos.name.endswith(".csv"):
                    df_up = pd.read_csv(arq_inscritos)
                else:
                    df_up = pd.read_excel(arq_inscritos)
                st.session_state.inscritos_escolinhas_df = df_up
                salvar_em_disco()
                st.success(f"Importados {len(df_up)} registros com sucesso!")
            except Exception as e:
                st.error(f"Erro ao ler arquivo: {e}")

        if not st.session_state.inscritos_escolinhas_df.empty:
            st.dataframe(st.session_state.inscritos_escolinhas_df.head(10), use_container_width=True)

# ==============================================================================
# MÓDULO 6: GRADE REGULAR COM TRAVA DE SEGURANÇA
# ==============================================================================
elif modulo == "Regras e disponibilidade":
    st.subheader("Regras pedagógicas configuráveis")
    st.markdown("#### Horários de aulas e intervalos")
    st.caption("Edite os seis tempos de cada segmento. As pausas entre aulas são os intervalos. O sexto tempo continua opcional por turma.")
    seg_h = st.selectbox("Segmento e turno", list(horarios_configurados()), key="seg_horario")
    tempos_atuais=horarios_configurados()[seg_h]
    duracoes={time_to_min(t["fim"])-time_to_min(t["inicio"]) for t in tempos_atuais}
    duracao=st.number_input("Duração da hora-aula regular (minutos)",min_value=1,max_value=180,value=next(iter(duracoes)) if len(duracoes)==1 else None,step=1,key="dur_regular_"+seg_h+"_"+str(st.session_state.get("_rev",0)))
    tabela_h = pd.DataFrame(tempos_atuais)
    if duracao is not None and duracoes!={int(duracao)}:
        try:
            tabela_h=pd.DataFrame(redimensionar_tempos_aula(tempos_atuais,int(duracao)))
            st.caption("Projeção com os intervalos existentes preservados. Confira antes de salvar.")
        except ValueError as e:
            st.error(str(e))
    edit_h = st.data_editor(tabela_h, hide_index=True, disabled=["aula"], key="horarios_"+seg_h+"_"+str(duracao)+"_"+str(st.session_state.get("_rev",0)),
        column_config={"aula":"Tempo","inicio":"Início (HH:MM)","fim":"Fim (HH:MM)"})
    if st.button("Salvar horários do segmento"):
        try:
            novo = dict(horarios_configurados())
            novo[seg_h] = edit_h.to_dict("records")
            anterior=horarios_configurados()
            st.session_state.horarios_segmentos = validar_horarios_segmentos(novo)
            ok, msg = salvar_em_disco()
            if ok:
                st.success(msg)
            else:
                st.session_state.horarios_segmentos=anterior
                st.error(msg)
            if not st.session_state.grade_gerada_df.empty:
                st.warning("A grade existente não foi recalculada. Gere outra grade quando desejar.")
        except ValueError as exc:
            st.error(str(exc))
    aulas_h = horarios_configurados()[seg_h]
    pausas = [f"{a['fim']}–{b['inicio']}" for a,b in zip(aulas_h,aulas_h[1:]) if time_to_min(b["inicio"]) > time_to_min(a["fim"])]
    st.caption("Intervalos configurados: " + (", ".join(pausas) or "nenhum"))
    st.divider()
    regras = st.session_state.regras
    st.markdown("#### Distribuição automática da carga semanal")
    st.caption("Informe os limites de aulas diárias por segmento e turno. O motor escolhe os dias estendidos pela carga curricular de cada turma. Sem esta opção, preserva-se a configuração anterior de Dias_6_Aula.")
    politicas=regras.get("distribuicao_diaria",{})
    seg_dist=st.selectbox("Segmento e turno para distribuição",list(horarios_configurados()),key="dist_dia_seg")
    max_tempos=len(horarios_configurados()[seg_dist])
    politica=politicas.get(seg_dist)
    with st.form("dist_dia_"+seg_dist+"_"+str(st.session_state.get("_rev",0))):
        automatica=st.checkbox("Motor define os dias de saída",value=politica is not None)
        novas={}
        for dia in DIAS_SEMANA:
            padrao_max=5 if seg_dist.endswith("Tarde") and dia in ("Segunda","Sexta") and regras.get("bloquear_extensao") else max_tempos
            padrao_max=min(padrao_max,max_tempos)
            l=(politica or {}).get(dia,{"minimo":min(5,padrao_max),"maximo":padrao_max})
            a,b=st.columns(2)
            minimo=a.number_input(dia+" — mínimo",0,max_tempos,min(int(l["minimo"]),max_tempos),step=1,key="dist_min_"+dia)
            maximo=b.number_input(dia+" — máximo",0,max_tempos,min(int(l["maximo"]),max_tempos),step=1,key="dist_max_"+dia)
            novas[dia]={"minimo":int(minimo),"maximo":int(maximo)}
        if st.form_submit_button("Salvar política de distribuição"):
            if automatica and any(v["minimo"]>v["maximo"] for v in novas.values()):
                st.error("O mínimo não pode exceder o máximo.")
            elif automatica and seg_dist.endswith("Tarde") and regras.get("bloquear_extensao") and any(novas[d]["maximo"]>5 for d in ("Segunda","Sexta")):
                st.error("Segunda e sexta estão limitadas a cinco aulas pela regra de extensão.")
            else:
                anterior=dict(regras)
                atualizado=dict(politicas)
                if automatica:
                    atualizado[seg_dist]=novas
                else:
                    atualizado.pop(seg_dist,None)
                st.session_state.regras=dict(regras,distribuicao_diaria=atualizado)
                ok,msg=salvar_em_disco()
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.session_state.regras=anterior
                    st.error(msg)
    with st.form("regras_form"):
        coord = st.number_input("Coordenação semanal por docente (minutos)", 0, 600, int(regras["coordenacao_min"]), step=5)
        intervalo = st.number_input("Intervalo mínimo entre turnos (minutos)", 0, 240, int(regras["intervalo_min"]), step=5)
        extensao = st.checkbox("Impedir sexta aula vespertina às segundas e sextas", value=bool(regras["bloquear_extensao"]))
        peso_janelas = st.slider("Importância da redução de períodos ociosos", 0, 5, int(regras.get("peso_janelas",1)), help="0 desativa; 5 aumenta a prioridade. A métrica inclui pausas dentro do turno, inclusive recreio, nesta versão.")
        if st.form_submit_button("Salvar regras"):
            st.session_state.regras = dict(regras,coordenacao_min=coord,intervalo_min=intervalo,bloquear_extensao=extensao,peso_janelas=peso_janelas)
            st.success("Regras salvas na sessão.")
    st.markdown("#### Preferências de disponibilidade")
    st.caption("Informe horários que o professor prefere evitar. Peso 1 a 5. Não bloqueiam aulas; o motor tenta respeitá-los.")
    pref = st.data_editor(st.session_state.preferencias_df, num_rows="dynamic", hide_index=True, key="pref_editor",
        column_config={"Professor":st.column_config.SelectboxColumn(options=st.session_state.professores_df["Professor"].tolist()),"Dia":st.column_config.SelectboxColumn(options=DIAS_SEMANA),"Peso":st.column_config.NumberColumn(min_value=1,max_value=5,step=1,default=3)})
    if st.button("Salvar preferências"):
        st.session_state.preferencias_df = pref
        ok, msg = salvar_em_disco()
        if ok:
            st.success(msg)
    st.caption("Informe os períodos indisponíveis e os horários de coordenação. O motor respeita esses compromissos; a distribuição automática da coordenação ainda não está disponível.")
    for chave, titulo in [("disponibilidade_df","Bloqueios individuais"),("coordenacao_df","Coordenação semanal")]:
        st.markdown("#### " + titulo)
        if chave=="coordenacao_df":
            st.caption("Horários fixos são opcionais. O motor calcula automaticamente os blocos restantes ao gerar a grade.")
        editado = st.data_editor(st.session_state[chave], num_rows="dynamic", key=chave+"_editor",
            column_config={"Professor":st.column_config.SelectboxColumn(options=st.session_state.professores_df["Professor"].tolist()), "Dia":st.column_config.SelectboxColumn(options=DIAS_SEMANA)})
        if st.button("Salvar " + titulo, key=chave+"_save"):
            st.session_state[chave] = editado
            st.success("Salvo na sessão.")
    st.markdown("#### Coordenação calculada na última geração")
    if st.session_state.coordenacao_gerada_df.empty:
        st.info("Nenhum horário automático calculado ainda.")
    else:
        st.dataframe(st.session_state.coordenacao_gerada_df,hide_index=True,use_container_width=True)
        st.caption("Resultado da última geração; mudanças posteriores nos cadastros exigem novo cálculo.")
        st.download_button("Baixar coordenação calculada",gerar_excel_bytes({"Fixada":st.session_state.coordenacao_df,"Automatica":st.session_state.coordenacao_gerada_df}),file_name="coordenacao_semanal.xlsx")

elif modulo == "Importação de cadastros":
    st.subheader("Importação e exportação de cadastros")
    chaves = {k:k.replace("_df","") for k in SCHEMAS if k not in ("grade_gerada_df","grade_historica_df","inscritos_escolinhas_df","coordenacao_gerada_df","grade_protegida_df","plantoes_referencia_df","plantoes_publicados_df","escolinhas_publicadas_df","disponibilidade_substituicoes_df","substituicoes_df")}
    modelo = io.BytesIO()
    with pd.ExcelWriter(modelo, engine="openpyxl") as writer:
        for k,v in chaves.items():
            pd.DataFrame(columns=SCHEMAS[k]).to_excel(writer, sheet_name=v, index=False)
    st.download_button("Baixar modelo Excel de cadastros", modelo.getvalue(), file_name="modelo_cadastros.xlsx")
    st.caption("Cada aba preenchida substitui apenas o cadastro correspondente. Abas ausentes são preservadas. Baixe um backup antes de importar.")
    arquivo = st.file_uploader("Importar planilha Excel", type=["xlsx"], key="cad_xlsx")
    if arquivo is not None:
        try:
            abas = pd.read_excel(arquivo, sheet_name=None, engine="openpyxl")
            novos = {}
            erros = []
            for k,v in chaves.items():
                if v not in abas:
                    continue
                df = abas[v].dropna(how="all")
                if df.empty:
                    continue
                faltam = set(SCHEMAS[k])-set(df.columns)
                if faltam:
                    erros.append(v + ": " + ", ".join(sorted(faltam)))
                else:
                    novos[k] = df[SCHEMAS[k]].copy()
            if erros:
                st.error("Colunas ausentes: " + "; ".join(erros))
            elif not novos:
                st.warning("Nenhuma aba reconhecida com registros.")
            else:
                for k,df in novos.items():
                    st.write(f"{chaves[k]}: {len(df)} registros")
                    st.dataframe(df.head(5), hide_index=True)
                if st.button("Confirmar substituição dos cadastros"):
                    for k,df in novos.items():
                        st.session_state[k] = df
                    st.success("Importação concluída nesta sessão. Gere um backup.")
        except Exception as e:
            st.error(f"Não foi possível importar: {e}")

elif modulo == "Análise da grade histórica":
    st.title("Análise da grade histórica")
    st.caption("Extração automática dos horários reais importados. Esta área é somente de consulta e não modifica a matriz do período atual.")
    hist = st.session_state.grade_historica_df.copy()
    if hist.empty:
        st.info("Importe a grade histórica em Consulta de horários.")
    else:
        matriz = hist.groupby(["Turma","Disciplina","Professor"],dropna=False).size().reset_index(name="Aulas_Semana")
        turma_total = hist.groupby(["Turma","Turno","Sala"],dropna=False).size().reset_index(name="Aulas_Semana")
        docente = hist.copy()
        docente["Professor"] = docente["Professor"].fillna("").astype(str).str.split("/")
        docente = docente.explode("Professor")
        docente["Professor"] = docente["Professor"].str.strip()
        docente = docente[docente["Professor"]!=""].copy()
        docente["Minutos"] = docente["Horario"].map(lambda h: time_to_min(str(h).split(" - ")[1])-time_to_min(str(h).split(" - ")[0]) if " - " in str(h) else 0)
        encontros = docente.drop_duplicates(["Professor","Dia","Horario"])
        carga = encontros.groupby("Professor").agg(Tempos_Semanais=("Horario","size"),Minutos_Semanais=("Minutos","sum")).reset_index()
        carga["Horas_Relogio"] = (carga["Minutos_Semanais"]/60).round(2)
        cad = set(st.session_state.professores_df["Professor"].dropna().astype(str).str.strip())
        carga["Cadastro"] = carga["Professor"].map(lambda n:"Correspondência exata" if n in cad else "Conferir identificação")
        compartilhadas = hist[hist["Professor"].fillna("").astype(str).str.contains("/",regex=False)].copy()
        c = st.columns(4)
        c[0].metric("Aulas registradas",len(hist))
        c[1].metric("Vínculos curriculares",len(matriz))
        c[2].metric("Turmas",hist["Turma"].nunique())
        c[3].metric("Docentes identificados",len(carga))
        abas = st.tabs(["Matriz curricular","Carga docente","Turmas e salas","Aulas compartilhadas","Conferência de cadastros","Prévia da nova matriz"])
        with abas[0]:
            st.caption("Quantidade semanal observada no horário importado, não uma proposta curricular para outro período.")
            filtro = st.multiselect("Filtrar turmas", sorted(matriz["Turma"].astype(str).unique()),key="analise_hist_turmas")
            st.dataframe(matriz[matriz["Turma"].isin(filtro)] if filtro else matriz,hide_index=True,use_container_width=True)
        with abas[1]:
            st.caption("Conta um encontro por professor, dia e intervalo idêntico, inclusive em aulas de turmas compartilhadas. Sobreposições parciais exigem conferência.")
            st.dataframe(carga,hide_index=True,use_container_width=True)
        with abas[2]:
            st.dataframe(turma_total,hide_index=True,use_container_width=True)
        with abas[3]:
            st.caption("Registros com mais de um nome de professor. Agrupamentos precisam ser confirmados antes de gerar nova grade.")
            st.dataframe(compartilhadas,hide_index=True,use_container_width=True)
        mapa = st.session_state.conciliacao_docentes
        sugestoes = sugerir_docentes(carga["Professor"],cad)
        sugestoes["Destino registrado"] = sugestoes["Nome histórico"].map(lambda n:mapa.get(n,{}).get("destino",""))
        sugestoes["Situação"] = sugestoes["Nome histórico"].map(lambda n: ("Registrado — "+mapa[n]["tipo"] if mapa[n]["destino"] in cad else "Registrado — falta cadastro individual") if n in mapa else "Conferência necessária")
        previa = aplicar_conciliacao_grade(hist,mapa)
        regras_turno = pd.DataFrame([{"Disciplina":partes[0],"Turno":partes[1],"Segmento":partes[2] if len(partes)>2 else "Todos","Professor":v["destino"]} for k,v in mapa.items() if k.startswith("disciplina_turno:") and "|" in k for partes in [k.split(":",1)[1].split("|",2)]],columns=["Disciplina","Turno","Segmento","Professor"])
        matriz_previa = previa.groupby(["Turma","Disciplina","Professor"],dropna=False).size().reset_index(name="Aulas_Semana")
        def situacao_previa(p):
            nomes = [n.strip() for n in p.split("/")]
            if any(n not in cad for n in nomes):
                return "Conferir cadastro individual"
            if len(nomes)>1:
                return "Conferir agrupamento"
            return "Vínculo no cadastro"
        matriz_previa["Situação"] = matriz_previa["Professor"].map(situacao_previa)
        with abas[4]:
            diverg = carga[carga["Cadastro"]=="Conferir identificação"]
            st.metric("Nomes sem correspondência exata",len(diverg))
            st.dataframe(sugestoes,hide_index=True,use_container_width=True)
            st.caption("Sugestões textuais não comprovam identidade. Identificações e substituições registradas são aplicadas apenas à prévia.")
            st.caption("Não são criados cadastros automaticamente. Compare abreviações, grafias e alterações do corpo docente.")
        with abas[5]:
            st.warning("Prévia para conferência, não grade oficial. As substituições não alteram a história nem a matriz atual.")
            if not regras_turno.empty:
                st.caption("Atribuições por disciplina e turno têm prioridade sobre correspondências de nomes.")
                st.dataframe(regras_turno,hide_index=True,use_container_width=True)
            st.dataframe(matriz_previa,hide_index=True,use_container_width=True)
            st.caption("Aulas compartilhadas e nomes sem cadastro individual precisam de validação antes da geração.")
        st.download_button("Baixar análise histórica em Excel",gerar_excel_bytes({"Matriz historica":matriz,"Carga docente":carga,"Turmas e salas":turma_total,"Compartilhadas":compartilhadas,"Conciliacao docente":sugestoes,"Previa nova matriz":matriz_previa,"Atribuicoes por turno":regras_turno}),file_name="analise_grade_historica.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

elif modulo == "Aulas compartilhadas":
    st.title("Aulas compartilhadas")
    st.caption("Cada grupo sincroniza as turmas indicadas e ocupa todos os docentes individuais uma única vez por encontro.")
    st.caption("Separe turmas com | e docentes com /. Horários de referência: Dia|HH:MM - HH:MM; Dia|HH:MM - HH:MM. Marque Fixar_Referencia somente após confirmar os horários.")
    atual = st.session_state.grupos_compartilhados_df
    editado = st.data_editor(atual,num_rows="dynamic",hide_index=True,use_container_width=True,key="editar_grupos_compartilhados",column_config={"Aulas_Semana":st.column_config.NumberColumn("Aulas/semana",min_value=1,step=1),"Fixar_Referencia":st.column_config.CheckboxColumn("Fixar horários")})
    if st.button("Validar e salvar agrupamentos",key="salvar_grupos_compartilhados"):
        try:
            slots = {r["Turma"]:obter_slots_ativos_turma(r) for _,r in st.session_state.turmas_df.iterrows()}
            validar_grupos_compartilhados(st.session_state.matriz_df,editado,slots)
            st.session_state.grupos_compartilhados_df = editado.copy()
            ok,msg = salvar_em_disco()
            if ok:
                st.success(msg)
        except (ValueError,KeyError,TypeError) as e:
            st.error(str(e))
    if not atual.empty:
        st.download_button("Baixar agrupamentos (.xlsx)",gerar_excel_bytes({"Agrupamentos":atual}),file_name="aulas_compartilhadas.xlsx")

elif modulo == "Diagnóstico de conflitos":
    st.title("Diagnóstico de conflitos")
    st.caption("Consulta não destrutiva por sobreposição real de minutos. Analisa uma grade regular por vez, sem misturar períodos.")
    origem = st.radio("Origem",["Grade histórica","Referência atualizada","Grade gerada"],horizontal=True,key="diag_origem")
    df = st.session_state.grade_gerada_df if origem=="Grade gerada" else st.session_state.grade_historica_df
    if origem=="Referência atualizada":
        df = aplicar_conciliacao_grade(df,st.session_state.conciliacao_docentes)
        st.warning("Simulação das novas atribuições nos horários históricos, não uma grade nova validada.")
    if df.empty:
        st.info("Nenhuma aula disponível nesta fonte.")
    else:
        diag = diagnosticar_grade(df)
        col = st.columns(4)
        for c,tipo in zip(col[:3],["Turma","Sala","Docente"]):
            c.metric(tipo,int(((diag["Tipo"]==tipo)&(diag["Situação"]=="Conferir sobreposição")).sum()))
        col[3].metric("Possíveis compartilhamentos",int((diag["Situação"]=="Possível compartilhamento").sum()))
        invalidos = int((diag["Tipo"]=="Dado inválido").sum())
        if invalidos:
            st.warning(f"{invalidos} registros não puderam ser analisados.")
        if diag.empty:
            st.success("Nenhuma sobreposição detectada nos registros analisados.")
        else:
            filtro = st.multiselect("Filtrar tipo",sorted(diag["Tipo"].unique()),key="diag_tipo")
            st.dataframe(diag[diag["Tipo"].isin(filtro)] if filtro else diag,hide_index=True,use_container_width=True)
        st.caption("Nomes são comparados literalmente após separar docentes por barra. Possível compartilhamento não é confirmação. Acompanhamentos, escolinhas, disponibilidade e coordenação ainda não fazem parte deste diagnóstico.")
        st.download_button("Baixar diagnóstico em Excel",gerar_excel_bytes({"Diagnostico":diag}),file_name="diagnostico_grade.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

elif modulo == "Proteção de turnos e turmas":
    st.title("Proteção integral de horários")
    st.caption("Preserva exatamente as aulas da seleção: professor, disciplina, sala, dia, horário e tempo. Se algum cadastro ficar incompatível, o motor rejeitará a geração em vez de mover aulas protegidas.")
    base=st.session_state.grade_gerada_df
    if base.empty:
        st.info("Publique primeiro uma grade regular para proteger seus horários. A referência histórica não é uma grade aprovada.")
    else:
        t=st.session_state.turmas_df[["Turma","Serie"]]
        ref=base.merge(t,on="Turma",how="left")
        turno=st.multiselect("Turnos inteiros",sorted(ref["Turno"].unique()),key="prot_turno")
        seg=st.multiselect("Segmentos inteiros",sorted(ref["Segmento"].unique()),key="prot_seg")
        serie=st.multiselect("Séries inteiras",sorted(ref["Serie"].dropna().unique()),key="prot_serie")
        turma=st.multiselect("Turmas específicas",sorted(ref["Turma"].unique()),key="prot_turma")
        mask=ref["Turno"].isin(turno)|ref["Segmento"].isin(seg)|ref["Serie"].isin(serie)|ref["Turma"].isin(turma)
        novas=ref.loc[mask,SCHEMAS["grade_gerada_df"]]
        st.metric("Aulas da seleção",len(novas))
        if st.button("Proteger seleção",disabled=novas.empty):
            anterior=st.session_state.grade_protegida_df.copy()
            df=pd.concat([anterior,novas],ignore_index=True).drop_duplicates()
            if df.duplicated(["Turma","Dia","Horario"]).any():
                st.error("Há uma fotografia anterior diferente no mesmo horário. Desproteja-a antes.")
            else:
                st.session_state.grade_protegida_df=df
                ok,msg=salvar_em_disco()
                if ok:
                    st.success(msg)
                else:
                    st.session_state.grade_protegida_df=anterior
    atual=st.session_state.grade_protegida_df
    st.metric("Aulas protegidas",len(atual))
    if not atual.empty:
        st.dataframe(atual.groupby(["Turno","Segmento","Turma"]).size().reset_index(name="Aulas protegidas"),hide_index=True)
        liberar=st.multiselect("Turmas para desproteger",sorted(atual["Turma"].unique()),key="prot_liberar")
        if st.button("Desproteger turmas selecionadas",disabled=not liberar):
            anterior=atual.copy()
            st.session_state.grade_protegida_df=atual[~atual["Turma"].isin(liberar)].reset_index(drop=True)
            ok,msg=salvar_em_disco()
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.session_state.grade_protegida_df=anterior
        st.download_button("Baixar aulas protegidas",gerar_excel_bytes({"Protegidas":atual}),file_name="aulas_protegidas.xlsx")
    st.caption("A proteção é aplicada às aulas da grade regular. A coordenação é calculada separadamente e ainda pode ser reorganizada para manter a viabilidade.")

elif modulo == "Outras unidades":
    st.title("Compromissos de outras unidades")
    st.caption("Cadastre ou importe a agenda fixa dos professores compartilhados. O nome do docente deve corresponder ao cadastro central. Não é necessário importar alunos nem a grade inteira da outra unidade.")
    st.warning("Sem a grade da outra unidade, a validação interunidades permanece incompleta. As margens de deslocamento são informadas pela escola; em branco equivalem a zero.")
    externos=st.data_editor(st.session_state.compromissos_externos_df,num_rows="dynamic",hide_index=True,use_container_width=True,key="externos_editor_"+str(st.session_state.get("_rev",0)),column_config={
        "Professor":st.column_config.SelectboxColumn(options=st.session_state.professores_df["Professor"].tolist()),
        "Dia":st.column_config.SelectboxColumn(options=DIAS_SEMANA),
        "Margem_Antes_Min":st.column_config.NumberColumn("Deslocamento antes (min)",min_value=0,max_value=240,step=1),
        "Margem_Depois_Min":st.column_config.NumberColumn("Deslocamento depois (min)",min_value=0,max_value=240,step=1)})
    st.download_button("Baixar modelo de importação",gerar_excel_bytes({"compromissos_externos":pd.DataFrame(columns=SCHEMAS["compromissos_externos_df"])}),file_name="modelo_outras_unidades.xlsx")
    if st.button("Validar e salvar compromissos externos"):
        try:
            eventos,pendentes=compromissos_cadastrados(externos,set(st.session_state.professores_df["Professor"]),"Outra unidade",externos=True)
            if pendentes:
                raise ValueError("Informe os professores de todos os compromissos.")
            anterior=st.session_state.compromissos_externos_df.copy()
            st.session_state.compromissos_externos_df=externos.reset_index(drop=True)
            ok,msg=salvar_em_disco()
            if ok:
                st.success(msg+" Revalide as grades existentes.")
            else:
                st.session_state.compromissos_externos_df=anterior
        except (ValueError,TypeError,KeyError) as e:
            st.error(str(e))

elif modulo == "Validação integrada":
    st.title("Validação integrada")
    st.caption("Cruza os horários aprovados, a coordenação e a agenda externa. Rascunhos não são tratados como compromissos confirmados.")
    regular=st.session_state.grade_gerada_df
    ap=st.session_state.plantoes_publicados_df
    esc=st.session_state.escolinhas_publicadas_df
    ext=st.session_state.compromissos_externos_df
    coord=pd.concat([st.session_state.coordenacao_df,st.session_state.coordenacao_gerada_df],ignore_index=True)
    c=st.columns(4)
    c[0].metric("Aulas regulares",len(regular))
    c[1].metric("Acompanhamentos",len(ap))
    c[2].metric("Escolinhas",len(esc))
    c[3].metric("Compromissos externos",len(ext))
    if regular.empty:
        st.warning("A grade regular ainda não foi publicada.")
    if ap.empty and not st.session_state.plantoes_df.empty:
        st.warning("Há acompanhamentos no rascunho, ainda não aprovados.")
    if esc.empty and not st.session_state.escolinhas_df.empty:
        st.warning("Há escolinhas no rascunho, ainda não aprovadas.")
    if ext.empty:
        st.warning("Não há compromissos externos cadastrados. A validação interunidades está incompleta se houver professores em comum.")
    rel=conflitos_integrados(regular,coord,ap,esc,ext,st.session_state.professores_df.set_index("Professor"),st.session_state.turmas_df,st.session_state.disponibilidade_df,int(st.session_state.regras["intervalo_min"]))
    st.metric("Alertas de integração",len(rel))
    if rel.empty:
        st.info("Nenhum conflito de integração detectado nos dados disponíveis. Isso não certifica módulos pendentes.")
    else:
        st.dataframe(rel,hide_index=True,use_container_width=True)
    st.download_button("Baixar horários e auditoria",gerar_excel_bytes({"Regular":regular,"Acompanhamentos":ap,"Escolinhas":esc,"Coordenação":coord,"Outras unidades":ext,"Alertas":rel}),file_name="horarios_integrados.xlsx")

elif modulo == "Fixação e movimentação de aulas":
    st.title("Fixação e movimentação de aulas")
    st.caption("A fixação é uma restrição obrigatória para a próxima geração. Não modifica a grade vigente nem a histórica.")
    fixas = st.session_state.aulas_fixadas_df
    matriz = st.session_state.matriz_df
    turmas = st.session_state.turmas_df
    def conferir_fixacoes(df):
        slots = {r["Turma"]:obter_slots_ativos_turma(r) for _,r in turmas.iterrows()}
        gl,gc = validar_grupos_compartilhados(matriz,st.session_state.grupos_compartilhados_df,slots)
        return resolver_aulas_fixadas(df,matriz,slots,gl,gc,int(st.session_state.regras["intervalo_min"]))
    def gravar_fixacoes(df):
        conferir_fixacoes(df)
        anterior = st.session_state.aulas_fixadas_df.copy()
        st.session_state.aulas_fixadas_df = df.reset_index(drop=True)
        ok,msg = salvar_em_disco()
        if not ok:
            st.session_state.aulas_fixadas_df = anterior
            st.error("Fixações não gravadas. Cadastro anterior preservado.")
        else:
            st.success(msg)
            st.rerun()
    if matriz.empty or turmas.empty:
        st.info("Cadastre as turmas e matriz curricular antes de fixar aulas.")
    else:
        st.metric("Fixações cadastradas",len(fixas))
        with st.expander("Adicionar fixação ou solicitar movimentação",expanded=True):
            turma = st.selectbox("Turma",sorted(set(matriz["Turma"]) & set(turmas["Turma"])),key="fix_turma")
            recorte = matriz[matriz["Turma"]==turma]
            if not recorte.empty:
                idx = st.selectbox("Disciplina e professor",recorte.index.tolist(),format_func=lambda i:str(recorte.loc[i,"Disciplina"])+" — "+str(recorte.loc[i,"Professor"]),key="fix_vinculo")
                linha = recorte.loc[idx]
                slots = obter_slots_ativos_turma(turmas[turmas["Turma"]==turma].iloc[0])
                ref = st.session_state.grade_gerada_df
                if ref.empty:
                    ref = aplicar_conciliacao_grade(st.session_state.grade_historica_df,st.session_state.conciliacao_docentes)
                    st.caption("Horários atuais exibidos: referência histórica atualizada, não grade oficial.")
                ocupadas = ref[ref["Turma"]==turma]
                def rotulo_slot(sl):
                    h = sl["Inicio"]+" - "+sl["Fim"]
                    atual = ocupadas[(ocupadas["Dia"]==sl["Dia"]) & (ocupadas["Horario"]==h)]
                    return sl["Dia"]+" | "+h+(" | "+str(atual.iloc[0]["Disciplina"])+" — "+str(atual.iloc[0]["Professor"]) if not atual.empty else "")
                if slots:
                    j = st.selectbox("Horário desejado",list(range(len(slots))),format_func=lambda j:rotulo_slot(slots[j]),key="fix_slot")
                    sl = slots[j]
                    if len(nomes_docentes(linha["Professor"]))>1:
                        st.info("A fixação se estende automaticamente a todas as turmas do agrupamento.")
                    if st.button("Adicionar fixação",key="fix_adicionar"):
                        nova = {"Turma":turma,"Disciplina":linha["Disciplina"],"Professor":linha["Professor"],"Dia":sl["Dia"],"Horario":sl["Inicio"]+" - "+sl["Fim"]}
                        try:
                            df = pd.concat([fixas,pd.DataFrame([nova])],ignore_index=True).drop_duplicates()
                            gravar_fixacoes(df)
                        except (ValueError,TypeError,KeyError) as e:
                            st.error(str(e))
        st.subheader("Fixações vigentes")
        editadas = st.data_editor(fixas,num_rows="dynamic",hide_index=True,use_container_width=True,key="fix_editor_"+str(st.session_state.get("_rev",0)))
        if st.button("Validar e salvar alterações nas fixações",key="fix_editar"):
            try:
                gravar_fixacoes(editadas)
            except (ValueError,TypeError,KeyError) as e:
                st.error(str(e))
        if not fixas.empty:
            st.download_button("Baixar fixações",gerar_excel_bytes({"Aulas fixadas":fixas}),file_name="aulas_fixadas.xlsx")
        st.warning("Para mover uma aula já fixada, altere ou remova sua fixação anterior. A geração é uma ação separada. Disponibilidade, atividades, coordenação e viabilidade global são verificadas pelo motor; a validação aqui verifica a estrutura das fixações.")

elif modulo == "Geração da grade regular":
    st.subheader("⚙️ Matriz Curricular e Geração da Grade Regular")

    st.markdown("#### 1. Matriz de Aulas por Turma e Professor")
    st.caption("Adicione ou edite as disciplinas e a quantidade de aulas semanais de cada turma. Quando a distribuição automática estiver habilitada, o motor escolhe os dias estendidos dentro dos limites configurados.")
    if st.session_state.matriz_df["Professor"].astype(str).str.contains("/",regex=False).any():
        st.info("Matriz com aulas compartilhadas. Configure os agrupamentos e os horários específicos em Aulas compartilhadas. A geração também exige coordenação e demais restrições válidas.")
    matriz_editada = st.data_editor(
        st.session_state.matriz_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "Turma": st.column_config.SelectboxColumn("Turma", options=st.session_state.turmas_df["Turma"].tolist(), required=True),
            "Professor": st.column_config.SelectboxColumn("Professor", options=sorted(set(st.session_state.professores_df["Professor"].dropna().astype(str)) | set(st.session_state.matriz_df["Professor"].dropna().astype(str))), required=True),
            "Aulas_Semana": st.column_config.NumberColumn("Aulas/Semana", min_value=1, max_value=10, step=1, required=True),
        }
    )
    if st.button("💾 Salvar Alterações na Matriz"):
        st.session_state.matriz_df = matriz_editada
        _, msg_s = salvar_em_disco()
        st.success(f"Matriz curricular salva! ({msg_s})")

    st.divider()
    st.markdown("#### 2. Calcular e revisar antes de publicar")
    st.caption(f"{len(st.session_state.aulas_fixadas_df)} fixações individuais e {len(st.session_state.grade_protegida_df)} aulas protegidas por escopo. Todas são obrigatórias.")
    st.info("Somente acompanhamentos e escolinhas aprovados, e compromissos externos cadastrados, bloqueiam a grade regular. Cadastros de referência não são bloqueios.")
    modos = ["Nova geração","Preservar grade oficial","Preservar referência histórica atualizada"]
    recuperada=recuperar_previa("regular")
    if api_config() and st.button("Atualizar rascunho salvo",key="atualizar_previa_regular"):
        recuperada=recuperar_previa("regular",forcar=True)
    modo_padrao=recuperada.get("modo") if recuperada else None
    modo = st.radio("Estratégia",modos,index=modos.index(modo_padrao) if modo_padrao in modos else (1 if not st.session_state.grade_gerada_df.empty else 2),horizontal=False,key="estrategia_geracao")
    referencia = None
    if modo=="Preservar grade oficial":
        referencia = st.session_state.grade_gerada_df.copy()
    elif modo=="Preservar referência histórica atualizada":
        referencia = aplicar_conciliacao_grade(st.session_state.grade_historica_df,st.session_state.conciliacao_docentes)
    sem_ref = referencia is not None and referencia.empty
    if sem_ref:
        st.warning("Não existe grade nessa fonte. Escolha outra estratégia.")
    if referencia is not None:
        st.caption("Prioridade: manter a disciplina no mesmo horário; depois manter professor e sala; por fim otimizar as demais preferências. Fixações e restrições continuam obrigatórias.")
    limite_calculo=st.selectbox("Tempo máximo de cálculo (segundos)",[30,60,90,120,180],index=2,key="limite_calculo_grade")
    st.caption("O limite é de busca matemática. Uma solução viável pode ser retornada antes do limite; o tempo de preparação e auditoria é adicional.")
    if st.button("Calcular prévia",type="primary",disabled=sem_ref):
        st.session_state.pop("_coord_resultado_temporario",None)
        with st.spinner("Calculando uma proposta de grade..."):
            base_snapshot = serializar_estado_json()
            df_res,msg = gerar_grade_ortools(referencia,limite_calculo)
            if df_res is not None:
                base_comparacao = referencia if referencia is not None else st.session_state.grade_gerada_df
                try:
                    diff,iguais = comparar_grades(base_comparacao,df_res)
                    ok_r,msg_r=salvar_previa("regular",{"grade":df_res,"coord":st.session_state.pop("_coord_resultado_temporario"),"modo":modo,"diff":diff,"iguais":iguais,"msg":msg})
                    if not ok_r:
                        st.warning(msg_r)
                except ValueError as e:
                    st.session_state.pop("_coord_resultado_temporario",None)
                    st.error(str(e))
            else:
                st.error(msg)
    previa = st.session_state.get("_previa_grade")
    if previa is not None:
        obsoleta = not previa_compativel(previa,serializar_estado_json(),int(st.session_state.get("_rev",0) or 0))
        if obsoleta:
            status_previa(previa)
            st.warning("A prévia foi preservada, mas os cadastros mudaram desde o cálculo. Não pode ser publicada sem recalcular.")
            st.download_button("Baixar prévia anterior",gerar_excel_bytes({"Previa":previa["grade"],"Alteracoes":previa["diff"],"Coordenacao":previa["coord"]}),file_name="previa_grade_anterior.xlsx")
            if st.button("Descartar prévia anterior"):
                if descartar_previa("regular",previa):
                    st.rerun()
                else:
                    st.error("Descarte não confirmado. Atualize o rascunho.")
        else:
            st.subheader("Prévia — ainda não publicada")
            status_previa(previa)
            st.caption("Estratégia utilizada no cálculo: "+str(previa["modo"]))
            st.info(previa["msg"])
            st.caption("A auditoria pós-cálculo verifica cobertura, carga curricular, fixações, sincronização, salas, docentes, coordenação e bloqueios cadastrados. Não substitui a validação pedagógica de dados pendentes.")
            diff = previa["diff"]
            c = st.columns(4)
            c[0].metric("Aulas propostas",len(previa["grade"]))
            c[1].metric("Horários idênticos",previa["iguais"])
            c[2].metric("Horários com alterações",len(diff))
            c[3].metric("Turmas afetadas",diff["Turma"].nunique())
            st.caption("Alterações contam células de horário, não deslocamentos individuais. Uma troca pode alterar duas células.")
            st.dataframe(diff,hide_index=True,use_container_width=True)
            with st.expander("Ver proposta completa"):
                st.dataframe(previa["grade"],hide_index=True,use_container_width=True)
                st.dataframe(previa["coord"],hide_index=True,use_container_width=True)
                saidas=previa["grade"].assign(Saida=previa["grade"]["Horario"].str.split(" - ").str[-1]).groupby(["Turma","Turno","Dia"],as_index=False).agg(Aulas=("Horario","size"),Saida=("Saida","max"))
                st.markdown("**Saídas calculadas por turma e dia**")
                st.dataframe(saidas,hide_index=True,use_container_width=True)
            st.download_button("Baixar prévia e comparação",gerar_excel_bytes({"Previa":previa["grade"],"Alteracoes":diff,"Coordenacao":previa["coord"]}),file_name="previa_grade.xlsx")
            confirmar = st.checkbox("Confirmo que revisei esta prévia e desejo publicá-la.",key="aprovar_previa_"+str(previa.get("geracao_id",id(previa))))
            if st.button("Publicar grade revisada",type="primary",disabled=not confirmar):
                autorizada,motivo=previa_publicavel(previa)
                if not autorizada:
                    st.error(motivo)
                    st.stop()
                anteriores = (st.session_state.grade_gerada_df.copy(),st.session_state.coordenacao_gerada_df.copy(),st.session_state.ultima_geracao)
                st.session_state.grade_gerada_df = previa["grade"].copy()
                st.session_state.coordenacao_gerada_df = previa["coord"].copy()
                st.session_state.ultima_geracao = datetime.now().strftime("%d/%m/%Y às %H:%M:%S")
                ok,msg_s = salvar_em_disco()
                if ok:
                    if not descartar_previa("regular",previa):
                        st.warning("Grade publicada, mas o rascunho não foi removido. Ele não poderá ser republicado sem uma nova revisão.")
                    st.success("Grade publicada. "+msg_s)
                else:
                    st.session_state.grade_gerada_df,st.session_state.coordenacao_gerada_df,st.session_state.ultima_geracao = anteriores
                    st.error("Nova grade não gravada. Grade anterior preservada.")
            if st.button("Descartar prévia"):
                if descartar_previa("regular",previa):
                    st.rerun()
                else:
                    st.error("Descarte não confirmado. Atualize o rascunho.")

    if not st.session_state.grade_gerada_df.empty:
        st.markdown(f"#### 📅 Grade Oficial Ativa (Gerada em: {st.session_state.ultima_geracao})")
        turma_filtro = st.selectbox("Visualizar grade da turma:", ["Todas"] + st.session_state.turmas_df["Turma"].tolist())
        df_view = st.session_state.grade_gerada_df
        if turma_filtro != "Todas":
            df_view = df_view[df_view["Turma"] == turma_filtro]
        st.dataframe(df_view, use_container_width=True, hide_index=True)
        gx1, gx2 = st.columns(2)
        with gx1:
            st.download_button(
                "📊 Baixar Grade Gerada (.xlsx)",
                data=gerar_excel_bytes({
                    "Grade_Filtrada": df_view,
                    "Grade_Completa": st.session_state.grade_gerada_df,
                    "Matriz_Curricular": st.session_state.matriz_df,
                    "Coordenacao_Fixada": st.session_state.coordenacao_df,
                    "Coordenacao_Automatica": st.session_state.coordenacao_gerada_df
                }),
                file_name=f"Grade_Regular_{datetime.now().strftime('%Y%m%d')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        with gx2:
            st.download_button(
                "📄 Baixar Grade Gerada (.pdf)",
                data=gerar_pdf_tabela_bytes(f"Grade Regular ({turma_filtro})", df_view),
                file_name=f"Grade_Regular_{datetime.now().strftime('%Y%m%d')}.pdf",
                mime="application/pdf"
            )

# ==============================================================================
# MÓDULO 7: IMPRESSÃO DUPLA PARA PORTAS DAS SALAS (PDF)
# ==============================================================================
elif modulo == "Consulta de horários":
    def exibir_semana_turma(df, chave, historico=False):
        if df.empty:
            st.info("Nenhuma aula disponível nesta fonte.")
            return
        turnos = sorted(df["Turno"].dropna().astype(str).unique())
        turno = st.selectbox("Turno", ["Todos"]+turnos,key=chave+"_turno")
        recorte = df if turno=="Todos" else df[df["Turno"].astype(str)==turno]
        turmas = sorted(recorte["Turma"].astype(str).unique())
        selecionadas = st.multiselect("Turmas",turmas,default=turmas,key=chave+"_turmas")
        mostrar_prof = st.checkbox("Mostrar professores",value=True,key=chave+"_prof")
        nomes = {"POR":"Português","MAT":"Matemática","HIS":"História","GEO":"Geografia","CIE":"Ciências","ING":"Inglês","EDF":"Ed. Física","ART":"Artes"}
        cores = {"POR":"#DBEAFE","MAT":"#DCFCE7","HIS":"#FEF3C7","GEO":"#CFFAFE","CIE":"#F3E8FF","ING":"#FCE7F3","EDF":"#FED7AA","ART":"#E0E7FF"}
        paleta = ["#DBEAFE","#DCFCE7","#FEF3C7","#F3E8FF","#FCE7F3","#CFFAFE","#FFE4D6","#E2E8F0"]
        for turma in selecionadas:
            g = recorte[recorte["Turma"].astype(str)==turma].copy()
            st.markdown("#### "+turma)
            st.caption(" · ".join(str(v) for v in g["Sala"].unique())+" | "+ " · ".join(str(v) for v in g["Segmento"].unique())+f" | {len(g)} aulas semanais")
            pares = set()
            for h in g["Horario"].astype(str):
                try:
                    a,b = [v.strip() for v in h.split(" - ",1)]
                    if time_to_min(a)<time_to_min(b):
                        pares.add((a,b))
                except Exception:
                    continue
            pausas = set()
            # Na grade histórica, inferir somente lacunas entre tempos consecutivos
            # efetivamente presentes; não aplicar configurações de outro ano.
            if historico:
                tempos = sorted(pares,key=lambda p:time_to_min(p[0]))
            else:
                segs = g["Segmento"].unique()
                tempos = [(x["inicio"],x["fim"]) for x in horarios_configurados().get(segs[0],[])] if len(segs)==1 else []
            for a,b in zip(tempos,tempos[1:]):
                if time_to_min(a[1])<time_to_min(b[0]):
                    pausa=(a[1],b[0])
                    if not any(intervals_overlap(time_to_min(pausa[0]),time_to_min(pausa[1]),time_to_min(x),time_to_min(y)) for x,y in pares):
                        pausas.add(pausa)
            linhas=sorted(pares|pausas,key=lambda p:(time_to_min(p[0]),time_to_min(p[1])))
            partes=['<div style="overflow-x:auto;margin-bottom:12px"><table style="width:100%;min-width:650px;border-collapse:separate;border-spacing:3px;table-layout:fixed;font-size:16px"><thead><tr>']
            for titulo in ["Horário","Seg","Ter","Qua","Qui","Sex"]:
                partes.append('<th style="background:#183451;color:white;padding:8px 4px;border-radius:5px;text-align:center">'+titulo+'</th>')
            partes.append('</tr></thead><tbody>')
            for ini,fim in linhas:
                partes.append('<tr><th style="text-align:center;font-size:16px;white-space:nowrap;padding:3px 2px">'+html.escape(ini+'–'+fim)+'</th>')
                for dia in DIAS_SEMANA:
                    itens=g[(g["Dia"]==dia)&(g["Horario"].astype(str).str.strip()==ini+" - "+fim)]
                    if (ini,fim) in pausas:
                        conteudo='<div style="background:#E5E7EB;color:#374151;border-radius:6px;padding:5px 4px;text-align:center;font-weight:700">Intervalo</div>'
                    elif itens.empty:
                        conteudo='<div style="background:#F1F5F9;color:#64748B;border-radius:6px;padding:5px 4px;text-align:center">—</div>'
                    else:
                        cards=[]
                        for _,e in itens.iterrows():
                            disc=str(e["Disciplina"])
                            cor=cores.get(disc,paleta[sum(ord(c) for c in disc)%len(paleta)])
                            prof='<div style="font-size:13px;margin-top:1px">'+html.escape(str(e["Professor"]))+'</div>' if mostrar_prof else ''
                            cards.append('<div style="background:'+cor+';color:#172033;border-radius:6px;padding:3px 4px;text-align:center;min-height:26px;line-height:1.2;overflow-wrap:anywhere">'+html.escape(nomes.get(disc,disc))+prof+'</div>')
                        conteudo="".join(cards)
                    partes.append('<td style="padding:0;vertical-align:middle">'+conteudo+'</td>')
                partes.append('</tr>')
            partes.append('</tbody></table></div>')
            st.markdown("".join(partes),unsafe_allow_html=True)
        if historico:
            st.caption("Intervalos históricos inferidos das lacunas entre tempos registrados; confira com o calendário da época.")

    def exibir_grade_geral(df, chave):
        if df.empty:
            st.info("Nenhuma aula disponível nesta fonte.")
            return
        turnos = sorted(df["Turno"].dropna().astype(str).unique())
        turno = st.selectbox("Turno", ["Todos"] + turnos, key=chave+"_turno")
        recorte = df.copy() if turno == "Todos" else df[df["Turno"].astype(str)==turno].copy()
        segmentos = sorted(recorte["Segmento"].dropna().astype(str).unique())
        seg = st.selectbox("Segmento", ["Todos"] + segmentos, key=chave+"_segmento")
        if seg != "Todos":
            recorte = recorte[recorte["Segmento"].astype(str)==seg].copy()
        modo = st.radio("Conteúdo das células",["Disciplina e professor","Disciplina","Professor"], horizontal=True,key=chave+"_conteudo")
        st.caption(f"{len(recorte)} aulas · {recorte['Turma'].nunique()} turmas. Deslize horizontalmente para consultar todas as colunas.")
        recorte["_celula"] = recorte["Disciplina"].astype(str) + " · " + recorte["Professor"].astype(str) if modo=="Disciplina e professor" else recorte["Disciplina" if modo=="Disciplina" else "Professor"].astype(str)
        recorte["_ordem_dia"] = recorte["Dia"].map({d:i for i,d in enumerate(DIAS_SEMANA)})
        recorte = recorte.sort_values(["_ordem_dia","Horario","Aula"])
        recorte["_linha"] = recorte["Dia"].astype(str)+" | "+recorte["Horario"].astype(str)
        ordem = recorte["_linha"].drop_duplicates().tolist()
        turmas = sorted(recorte["Turma"].astype(str).unique())
        tabela = recorte.pivot_table(index="_linha",columns="Turma",values="_celula",aggfunc=lambda vals:" / ".join(dict.fromkeys(vals)),sort=False).reindex(index=ordem,columns=turmas).fillna("")
        tabela.index.name = "Dia / horário"
        st.dataframe(tabela, use_container_width=True, height=min(1000, 36*(len(tabela)+1)))
        st.download_button("Baixar grade geral em Excel",gerar_excel_bytes({"Grade geral":tabela.reset_index()}),file_name="grade_geral.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",key=chave+"_exportar")


    st.title("Consulta de horários")
    st.caption("Consulte a grade gerada ou a grade histórica importada, sem recalcular ou modificar a grade oficial.")
    tipo = st.radio("Consultar por", ["Grade semanal","Grade geral","Turma","Professor","Sala"], horizontal=True, key="consulta_tipo")
    with st.expander("Importar grade histórica do Urânia", expanded=st.session_state.grade_historica_df.empty):
        st.caption("Importe o CSV consolidado dos relatórios reais. A importação não altera a matriz curricular nem a grade gerada.")
        arq_hist = st.file_uploader("Arquivo CSV da grade histórica", type=["csv"], key="historico_csv")
        if arq_hist is not None:
            try:
                hist = pd.read_csv(arq_hist, dtype=str, keep_default_na=False, encoding="utf-8-sig")
                cols_hist = SCHEMAS["grade_historica_df"]
                if not set(cols_hist).issubset(hist.columns):
                    raise ValueError("O arquivo não possui todas as colunas exigidas.")
                hist = hist[cols_hist].apply(lambda c: c.str.strip())
                if hist.empty or hist.eq("").any().any():
                    raise ValueError("Há campos vazios no arquivo.")
                if not hist["Dia"].isin(DIAS_SEMANA).all():
                    raise ValueError("Há dias inválidos.")
                if hist.duplicated(["Turma","Dia","Aula"]).any():
                    raise ValueError("Há posições duplicadas na grade.")
                for horario in hist["Horario"]:
                    ini_h, fim_h = horario.split(" - ",1)
                    if not all(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",v) for v in (ini_h,fim_h)) or not time_to_min(ini_h)<time_to_min(fim_h):
                        raise ValueError("Horário inválido: "+horario)
                st.write(f"{len(hist)} aulas de {hist['Turma'].nunique()} turmas.")
                exibir_semana_turma(hist,"previa_hist_semana",historico=True)
                if st.button("Confirmar importação histórica",key="importar_historico"):
                    st.session_state.grade_historica_df = hist
                    ok,msg = salvar_em_disco()
                    if ok:
                        st.success(msg)
                        st.rerun()
            except Exception as e:
                st.error("Não foi possível importar: "+str(e))
    fontes = ["Grade gerada", "Grade histórica importada"]
    fonte = st.radio("Origem dos horários", fontes, index=1 if st.session_state.grade_gerada_df.empty and not st.session_state.grade_historica_df.empty else 0, horizontal=True, key="fonte_consulta")
    historica = fonte == fontes[1]
    base = st.session_state.grade_historica_df.copy() if historica else st.session_state.grade_gerada_df.copy()
    if historica:
        st.info("Consulta histórica. Estes horários não serão tratados como a grade oficial do novo período.")
    if tipo == "Grade semanal":
        exibir_semana_turma(base,"consulta_semana",historico=historica)
    elif tipo == "Grade geral":
        exibir_grade_geral(base,"consulta_geral")
    else:
        cad = {"Turma":st.session_state.turmas_df["Turma"],"Professor":st.session_state.professores_df["Professor"],"Sala":st.session_state.turmas_df["Sala"]}
        if tipo == "Professor":
            nomes_base = {n.strip() for v in base[tipo].dropna() for n in str(v).split("/") if n.strip()}
            nomes_cad = {n.strip() for v in cad[tipo].dropna() for n in str(v).split("/") if n.strip()}
            opcoes = sorted(nomes_base if historica else nomes_base | nomes_cad)
        else:
            opcoes = sorted({str(v).strip() for v in base[tipo].dropna() if str(v).strip()} | (set() if historica else {str(v).strip() for v in cad[tipo].dropna() if str(v).strip()}))
        if not opcoes:
            st.info("Cadastre os dados institucionais para consultar os horários.")
        else:
            escolhido = st.selectbox("Selecionar " + tipo.lower(), opcoes, key="consulta_"+tipo)
            filtro = base[tipo].astype(str).map(lambda v: escolhido in [n.strip() for n in v.split("/")]) if tipo == "Professor" else base[tipo].astype(str).str.strip() == escolhido
            grade = base[filtro].copy()
            if not historica:
                st.caption("Grade oficial gerada em: " + str(st.session_state.ultima_geracao or "ainda não gerada"))
            eventos = []
            for _, linha in grade.iterrows():
                try:
                    ini, fim = [t.strip() for t in str(linha["Horario"]).split(" - ",1)]
                    if not 0 <= time_to_min(ini) < time_to_min(fim) <= 1440:
                        raise ValueError()
                    eventos.append({"Dia":linha["Dia"],"Inicio":ini,"Fim":fim,"Disciplina":str(linha["Disciplina"]),"Turma":str(linha["Turma"]),"Professor":str(linha["Professor"]),"Sala":str(linha["Sala"]),"Tipo":"Aula regular"})
                except Exception:
                    st.warning("Uma linha da grade possui horário inválido e não foi exibida.")
            if not historica and tipo == "Professor" and st.checkbox("Incluir acompanhamentos, escolinhas e coordenação cadastrados", value=True):
                for chave, rotulo, campo in [("plantoes_publicados_df","Acompanhamento","Disciplina"),("escolinhas_publicadas_df","Escolinha","Modalidade"),("compromissos_externos_df","Outra unidade","Atividade"),("coordenacao_df","Coordenação fixa",None),("coordenacao_gerada_df","Coordenação calculada",None)]:
                    for _, linha in st.session_state[chave].iterrows():
                        if str(linha.get("Professor","")).strip() != escolhido:
                            continue
                        try:
                            ini, fim = str(linha["Inicio"]),str(linha["Fim"])
                            if not 0 <= time_to_min(ini) < time_to_min(fim) <= 1440:
                                raise ValueError()
                            for dia in str(linha["Dia"]).split(","):
                                dia = dia.strip()
                                if dia in DIAS_SEMANA:
                                    eventos.append({"Dia":dia,"Inicio":ini,"Fim":fim,"Disciplina":str(linha.get(campo,rotulo)) if campo else rotulo,"Turma":str(linha.get("Series_Atendidas","")),"Professor":escolhido,"Sala":str(linha.get("Unidade","")),"Tipo":rotulo})
                        except Exception:
                            st.warning("Uma atividade cadastrada possui horário inválido.")
            if not eventos:
                st.info("Nenhum horário disponível nesta fonte para a seleção.")
            else:
                df_eventos = pd.DataFrame(eventos).drop_duplicates()
                horarios = sorted({(e["Inicio"],e["Fim"]) for e in eventos},key=lambda p:(time_to_min(p[0]),time_to_min(p[1])))
                regulares = df_eventos[df_eventos["Tipo"]=="Aula regular"]
                c = st.columns(3)
                c[0].metric("Aulas regulares",len(regulares))
                c[1].metric("Outras atividades",len(df_eventos)-len(regulares))
                c[2].metric("Dias com atividades",df_eventos["Dia"].nunique())
                paleta = ["#DBEAFE","#DCFCE7","#FEF3C7","#F3E8FF","#FCE7F3","#CFFAFE","#FFE4D6","#E2E8F0"]
                h = ['<div style="overflow-x:auto"><table style="border-collapse:collapse;width:100%;min-width:720px;font-size:13px"><thead><tr><th style="padding:10px;border:1px solid #CBD5E1">Horário</th>']
                for dia in DIAS_SEMANA:
                    h.append('<th style="padding:10px;border:1px solid #CBD5E1">'+html.escape(dia)+'</th>')
                h.append('</tr></thead><tbody>')
                for ini,fim in horarios:
                    h.append('<tr><th style="padding:8px;white-space:nowrap;border:1px solid #CBD5E1">'+html.escape(ini+'–'+fim)+'</th>')
                    for dia in DIAS_SEMANA:
                        itens = df_eventos[(df_eventos["Dia"]==dia)&(df_eventos["Inicio"]==ini)&(df_eventos["Fim"]==fim)]
                        h.append('<td style="border:1px solid #CBD5E1;padding:4px;vertical-align:top;min-width:110px">')
                        for _, e in itens.iterrows():
                            cor = paleta[sum(ord(ch) for ch in e["Disciplina"])%len(paleta)]
                            detalhe = " · ".join(str(e[k]) for k in ("Turma","Professor","Sala") if k != tipo and str(e[k]).strip())
                            h.append('<div style="background:'+cor+';color:#172033;border-radius:5px;padding:7px;margin:2px 0;overflow-wrap:anywhere"><strong>'+html.escape(e["Disciplina"])+'</strong><br>'+html.escape(detalhe)+'<br><small>'+html.escape(e["Tipo"])+'</small></div>')
                        if itens.empty:
                            h.append('<span style="opacity:.5">—</span>')
                        h.append('</td>')
                    h.append('</tr>')
                h.append('</tbody></table></div>')
                st.markdown("".join(h),unsafe_allow_html=True)
                st.caption("As linhas representam intervalos reais de início e fim, inclusive quando os segmentos têm esquemas diferentes. Espaços vazios não significam necessariamente disponibilidade.")
                st.download_button("Baixar consulta em Excel",gerar_excel_bytes({"Horario":df_eventos}),file_name="consulta_horario.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                with st.expander("Ver registros detalhados"):
                    st.dataframe(df_eventos,hide_index=True)

elif modulo == "Histórico de versões":
    st.title("Histórico de versões")
    st.caption("Cópias automáticas de cada gravação confirmada no banco institucional.")
    if not api_config() or st.session_state.get("_papel_workspace") != "admin":
        st.warning("Disponível somente para administradores autenticados.")
    else:
        try:
            inst = st.session_state["_workspace_loaded"]
            token = token_atual()
            versoes = api_request("/rest/v1/historico_versoes?select=revisao,atualizado_em,arquivado_em,autor_id,autor_nome,campos_alterados&instituicao_id=eq."+inst+"&order=revisao.desc&limit=100", token=token) or []
            if not versoes:
                st.info("Ainda não há versões arquivadas.")
            else:
                atual_rev = st.session_state.get("_rev",0)
                st.metric("Revisão atual da sessão", atual_rev)
                st.caption("Exibindo até 100 versões mais recentes. Os arquivos não são excluídos por esta tela.")
                def rotulo_versao(v):
                    hora = pd.Timestamp(v["atualizado_em"]).tz_convert("America/Sao_Paulo").strftime("%d/%m/%Y às %H:%M:%S")
                    return f"Revisão {v['revisao']} — {hora}" + (" (sessão atual)" if v["revisao"]==atual_rev else "")
                selecionada = st.selectbox("Escolha uma versão",versoes,format_func=rotulo_versao,key="hist_rev")
                rev = int(selecionada["revisao"])
                st.caption("Responsável pela gravação: "+str(selecionada.get("autor_nome") or "Não registrado (versão anterior ou manutenção administrativa)"))
                campos=selecionada.get("campos_alterados")
                if campos is not None:
                    st.caption("Cadastros alterados: "+(", ".join(campos) if campos else "Nenhum campo de dados"))
                linhas = api_request("/rest/v1/historico_versoes?select=dados&instituicao_id=eq."+inst+"&revisao=eq."+str(rev),token=token)
                if not linhas:
                    st.warning("Versão indisponível.")
                else:
                    dados = linhas[0]["dados"]
                    conteudo = json.dumps(dados,ensure_ascii=False,indent=2,allow_nan=False)
                    resumo = [{"Cadastro":nome,"Registros":len(dados.get(chave,[]))} for nome,chave in [("Turmas","turmas_df"),("Professores","professores_df"),("Matriz curricular","matriz_df"),("Acompanhamentos","plantoes_df"),("Escolinhas","escolinhas_df"),("Grade histórica","grade_historica_df"),("Grade gerada","grade_gerada_df"),("Calendário","calendario_df")]]
                    st.dataframe(pd.DataFrame(resumo),hide_index=True,use_container_width=True)
                    st.download_button("Baixar esta versão (.json)",conteudo.encode("utf-8"),file_name=f"backup_revisao_{rev}.json",mime="application/json",key="hist_download")
                    if rev != atual_rev:
                        st.warning("Restaurar uma versão substitui o estado atual. A revisão anterior ficará arquivada; a restauração criará uma nova revisão.")
                        pendente = serializar_estado_json()!=st.session_state.get("_saved_state")
                        if pendente:
                            st.warning("Há alterações pendentes. Salve ou baixe o estado atual antes de restaurar.")
                        completa = all(k in dados and isinstance(dados[k],list) for k in SCHEMAS if k not in ("grupos_compartilhados_df","coordenacao_gerada_df","aulas_fixadas_df","plantoes_referencia_df","plantoes_publicados_df","escolinhas_publicadas_df","compromissos_externos_df","grade_protegida_df","disponibilidade_substituicoes_df","substituicoes_df")) and all(k in dados for k in ("brand","regras","horarios_segmentos","periodo_letivo","ultima_geracao"))
                        if not completa:
                            st.warning("Versão com estrutura anterior ou incompleta. Baixe o arquivo para conferência; a restauração direta está desativada.")
                        confirmar = st.checkbox("Confirmo a restauração desta versão completa",key=f"hist_confirm_{rev}")
                        if st.button("Restaurar versão selecionada",disabled=pendente or not completa or not confirmar,key=f"hist_restore_{rev}"):
                            anterior = serializar_estado_json()
                            try:
                                restaurar_estado_json(conteudo)
                                ok,msg = salvar_em_disco()
                                if not ok:
                                    restaurar_estado_json(anterior)
                                    st.error("Restauração não confirmada. Estado anterior mantido na sessão. Confira o banco antes de tentar novamente.")
                                else:
                                    st.session_state["_aviso_backup"] = f"Revisão {rev} restaurada. " + msg
                                    st.rerun()
                            except Exception:
                                restaurar_estado_json(anterior)
                                st.error("Não foi possível restaurar esta versão. Estado anterior mantido.")
        except Exception:
            st.error("Não foi possível consultar o histórico. Verifique a conexão e as permissões.")

elif modulo == "Impressão e relatórios":
    st.subheader("🖨️ Impressão Dupla para Portas das Salas (PDF A4)")
    st.write("Gera um arquivo PDF A4 por sala física com o timbre da escola, exibindo o horário da turma da **Manhã na parte superior** e o da turma da **Tarde na parte inferior** da mesma folha.")

    salas_disponiveis = sorted(st.session_state.turmas_df["Sala"].unique())
    salas_escolhidas = st.multiselect(
        "Selecione as salas para gerar o PDF:",
        options=salas_disponiveis,
        default=salas_disponiveis
    )

    if st.button("📄 Gerar Arquivo PDF das Salas", type="primary", disabled=len(salas_escolhidas) == 0):
        pdf_bytes = gerar_pdf_salas_bytes(salas_escolhidas)
        st.download_button(
            label="⬇️ Baixar PDF Pronto para Impressão (Portas das Salas)",
            data=pdf_bytes,
            file_name=f"Horarios_Portas_Salas_{datetime.now().strftime('%Y%m%d')}.pdf",
            mime="application/pdf"
        )


elif modulo == "Calendário acadêmico":
    st.title("Calendário acadêmico por unidade")
    st.caption("Cada unidade possui período letivo e eventos próprios. A Sede mantém o calendário já integrado ao motor; as demais unidades podem preparar seus calendários antes da ativação de suas grades.")
    try:
        unidades,_=consultar_cadastro_unidades()
    except Exception:
        unidades=[]
        st.error("Não foi possível consultar as unidades.")
    if not api_config():
        unidades=[{"id":"local","nome":"Ambiente temporário","situacao":"operacional"}]
    if not unidades:
        st.info("Cadastre uma unidade em Administração / Unidades e coordenadores.")
    else:
        unidade=unidade_selecionada if api_config() else unidades[0]
        if unidade is None:
            st.warning("Selecione uma unidade antes de importar o calendário.")
            st.stop()
        uid=unidade["id"]
        ambiente=ambiente_selecionado if api_config() else None
        if unidade["situacao"]!="operacional":
            dados=ambiente["dados"]
            periodo=dict(dados.get("periodo_letivo",{"inicio":"","fim":""}))
            eventos=pd.DataFrame(dados.get("calendario_df",[]),columns=SCHEMAS["calendario_df"])
            rev_cal=ambiente["revisao"]
        else:
            periodo,eventos=calendario_da_unidade(unidade,st.session_state.periodo_letivo,st.session_state.calendario_df,st.session_state.calendarios_unidades)
            rev_cal=st.session_state.get("_rev",0)
        chave=uid+"_"+str(rev_cal)+"_"+str(st.session_state.get("_cal_versao_local",0))
        aviso=st.session_state.pop("_aviso_calendario",None)
        if aviso:
            st.success(aviso)
        if unidade["situacao"]!="operacional":
            st.info("Calendário independente em preparação. A grade desta unidade ainda não está ativada; as datas não alteram os horários da Sede.")
        arquivo=st.file_uploader("Enviar calendário da unidade",type=["pdf","xlsx","csv"],key="cal_import_"+chave,help="Envie o calendário oficial em PDF, Excel ou CSV.")
        if arquivo:
            try:
                identificador=hashlib.sha256(arquivo.getvalue()).hexdigest()[:16]
                import_key=chave+"_"+identificador
                periodo_import=dict(periodo)
                if arquivo.name.lower().endswith(".pdf"):
                    ano_pdf=st.number_input("Ano de referência (confira se há datas sem ano no PDF)",min_value=2000,max_value=2100,value=pd.Timestamp(periodo["inicio"]).year if periodo.get("inicio") else datetime.now().year+1,step=1,key="cal_ano_"+import_key)
                    df_import,texto_pdf=ler_calendario_pdf(arquivo.getvalue(),ano_pdf)
                    st.warning("Extração textual preliminar. Confira as datas e suspensões. Cores, intervalos e PDFs digitalizados não são interpretados automaticamente.")
                    with st.expander("Texto extraído"):
                        st.text(texto_pdf or "PDF sem texto selecionável.")
                elif arquivo.name.lower().endswith(".xlsx"):
                    with pd.ExcelFile(io.BytesIO(arquivo.getvalue())) as livro:
                        df_import=pd.read_excel(livro,sheet_name="Calendario" if "Calendario" in livro.sheet_names else 0)
                        if "Periodo" in livro.sheet_names:
                            p=pd.read_excel(livro,sheet_name="Periodo").fillna("")
                            if len(p)==1 and {"inicio","fim"}.issubset(p.columns):
                                periodo_import=validar_periodo_calendario(p.iloc[0]["inicio"],p.iloc[0]["fim"])
                else:
                    df_import=pd.read_csv(io.BytesIO(arquivo.getvalue()),sep=None,engine="python")
                if not set(SCHEMAS["calendario_df"]).issubset(df_import.columns):
                    st.error("Não foi possível identificar as colunas Data, Evento e Suspender_Aulas.")
                elif df_import.empty:
                    st.warning("Nenhum evento reconhecido. Envie um PDF com texto selecionável ou uma planilha estruturada.")
                else:
                    st.subheader("Conferência da importação")
                    st.caption("Revise apenas o que o sistema extraiu. O calendário anterior permanece intacto até a confirmação.")
                    df_import=df_import[SCHEMAS["calendario_df"]].fillna("")
                    df_import["Data"]=df_import["Data"].map(lambda v:v.date().isoformat() if isinstance(v,(datetime,pd.Timestamp)) else str(v))
                    revisado=st.data_editor(df_import,hide_index=True,num_rows="dynamic",key="cal_previa_"+import_key,column_config={"Suspender_Aulas":st.column_config.SelectboxColumn("Suspende aulas em toda a unidade?",options=["Sim","Não"])})
                    with st.expander("Conferir período letivo",expanded=not bool(periodo_import.get("inicio") and periodo_import.get("fim"))):
                        st.caption("Datas inicial e final precisam estar identificadas ou confirmadas. Não são inferidas a partir do primeiro e último evento.")
                        a,b=st.columns(2)
                        ini=a.date_input("Início",value=pd.Timestamp(periodo_import["inicio"]).date() if periodo_import.get("inicio") else None,key="cal_ini_"+import_key)
                        fim=b.date_input("Fim",value=pd.Timestamp(periodo_import["fim"]).date() if periodo_import.get("fim") else None,key="cal_fim_"+import_key)
                    novo_periodo={"inicio":ini.isoformat() if ini else "","fim":fim.isoformat() if fim else ""}
                    acao=st.radio("Importação",["Acrescentar aos eventos existentes","Substituir todos os eventos desta unidade"],key="cal_acao_"+import_key) if not eventos.empty else "Substituir todos os eventos desta unidade"
                    confirmou=st.checkbox("Conferi as datas e suspensões desta unidade.",key="cal_confirma_"+import_key)
                    if st.button("Confirmar importação",disabled=not confirmou or revisado.empty or not ini or not fim,key="cal_conf_import_"+import_key,type="primary"):
                        novos=pd.concat([eventos,revisado],ignore_index=True) if acao.startswith("Acrescentar") else revisado
                        gravar_calendario_unidade(unidade,novo_periodo,novos,ambiente=ambiente)
            except Exception as e:
                st.error("Não foi possível importar: "+str(e))
        if not eventos.empty:
            with st.expander("Consultar calendário salvo"):
                st.dataframe(eventos,hide_index=True,use_container_width=True)
        resumo=resumo_dias_calendario(periodo,eventos)
        if not resumo.empty:
            st.subheader("Projeção de dias com aulas regulares")
            st.metric("Dias úteis disponíveis",int(resumo["Dias disponíveis"].sum()))
            st.dataframe(resumo,hide_index=True,use_container_width=True)
            st.bar_chart(resumo.set_index("Dia")["Dias disponíveis"])
            st.caption("Projeção de segunda a sexta dentro do período cadastrado. Não constitui validação legal dos dias letivos; sábados letivos e suspensões parciais não são contabilizados.")
        st.download_button("Exportar calendário desta unidade",gerar_excel_bytes({"Calendario":eventos,"Periodo":pd.DataFrame([periodo]),"Resumo":resumo}),file_name="calendario_"+uid+".xlsx",key="cal_export_"+chave)

# Persiste alterações confirmadas pelos módulos, inclusive os que não chamam salvar_em_disco.
if api_config() and st.session_state.get("_workspace_loaded") and not em_preparacao:
    salvar_em_disco()
