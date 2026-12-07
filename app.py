import streamlit as st
import pandas as pd
from ortools.sat.python import cp_model
from fpdf import FPDF
import io
import base64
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

# Dias com 6ª aula ativa para cada turma real da escola piloto
DIAS_6_AULA_PILOTO = {
    # Fund II Manhã
    "6º A": ["Segunda"],
    "6º B": ["Quarta"],
    "7º A": ["Terça"],
    "7º B": ["Terça"],
    "8º A": ["Terça", "Quarta", "Sexta"],
    "8º B": ["Segunda", "Terça", "Sexta"],
    "8º C": ["Segunda", "Quarta", "Sexta"],
    "9º A": ["Terça", "Quarta", "Quinta"],
    "9º B": ["Segunda", "Terça", "Quarta"],
    # Médio Manhã (6ª aula todos os dias)
    "1ª A": DIAS_SEMANA, "1ª B": DIAS_SEMANA, "1ª C": DIAS_SEMANA, "1ª D": DIAS_SEMANA,
    "2ª A": DIAS_SEMANA, "2ª B": DIAS_SEMANA, "2ª C": DIAS_SEMANA,
    "3ª A": DIAS_SEMANA, "3ª B": DIAS_SEMANA, "3ª C": DIAS_SEMANA, "3ª D": DIAS_SEMANA,
    # Fund II Tarde (Seg e Sex saída obrigatória às 17:50)
    "6º C": ["Quarta"],
    "6º D": ["Terça"],
    "7º C": ["Quinta"],
    "7º D": ["Terça"],
    "8º D": ["Terça", "Quarta", "Quinta"],
    "9º C": ["Terça", "Quarta", "Quinta"],
    "9º D": ["Terça", "Quarta", "Quinta"],
}

LISTA_PROFESSORES_PILOTO = [
    "Patrícia", "Alexandre Rosa", "Atualpa", "Luciana", "Cláudio", "Mayco", "Aníbal",
    "Catharina", "Fernanda", "Carolina", "Beatriz Santos", "Amanda", "André", "Gerusa",
    "Elaine", "Maria de Jesus", "Clébia", "Cristiane", "Renato", "Érick", "Edson",
    "Gabriel", "Fábio", "Estanislau", "Felipe Augusto", "Edgar", "Lester", "Priscila",
    "Alessandra", "Beatriz", "Adriana", "Lívia", "Fabiano", "Djalma", "Aguinelo",
    "Edilson", "Vivianne", "Márcio Lima", "Edvan", "Luiz Gustavo", "Tainá",
    "Henrique e Rodrigo", "Muryllo", "Alexandre Simeão", "Moisés", "Tayara",
    "Gilmar Júnior", "Kamila", "Nando", "Rodrigo", "Isabela", "Strawinsky", "Ítalo"
]

def init_session_state():
    if "brand" not in st.session_state:
        st.session_state.brand = {
            "escola_nome": "Colégio Rogacionista - Base Física II / Unidade Brasília",
            "subtitulo": "Coordenação Pedagógica • Grade Horária Oficial",
            "cor_primaria": "#990000",
            "cor_secundaria": "#DC4900",
            "cor_destaque": "#FEC600",
            "logo_bytes": None,
            "licenca_ativa": True,
            "plano": "Anual Pro (Hotmart)"
        }

    if "turmas_df" not in st.session_state:
        dados_turmas = [
            # Fund II Manhã (Salas 01 a 09)
            {"Turma": "6º A", "Serie": "6º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 01", "Dias_6_Aula": "Segunda"},
            {"Turma": "6º B", "Serie": "6º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 02", "Dias_6_Aula": "Quarta"},
            {"Turma": "7º A", "Serie": "7º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 03", "Dias_6_Aula": "Terça"},
            {"Turma": "7º B", "Serie": "7º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 04", "Dias_6_Aula": "Terça"},
            {"Turma": "8º A", "Serie": "8º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 05", "Dias_6_Aula": "Terça, Quarta, Sexta"},
            {"Turma": "8º B", "Serie": "8º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 06", "Dias_6_Aula": "Segunda, Terça, Sexta"},
            {"Turma": "8º C", "Serie": "8º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 07", "Dias_6_Aula": "Segunda, Quarta, Sexta"},
            {"Turma": "9º A", "Serie": "9º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 08", "Dias_6_Aula": "Terça, Quarta, Quinta"},
            {"Turma": "9º B", "Serie": "9º Ano", "Segmento": "Fund II Manhã", "Turno": "Manhã", "Sala": "Sala 09", "Dias_6_Aula": "Segunda, Terça, Quarta"},
            # Médio Manhã (Salas 10 a 20)
            {"Turma": "1ª A", "Serie": "1ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 10", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "1ª B", "Serie": "1ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 11", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "1ª C", "Serie": "1ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 12", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "1ª D", "Serie": "1ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 13", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "2ª A", "Serie": "2ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 14", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "2ª B", "Serie": "2ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 15", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "2ª C", "Serie": "2ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 16", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "3ª A", "Serie": "3ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 17", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "3ª B", "Serie": "3ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 18", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "3ª C", "Serie": "3ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 19", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            {"Turma": "3ª D", "Serie": "3ª Série EM", "Segmento": "Médio Manhã", "Turno": "Manhã", "Sala": "Sala 20", "Dias_6_Aula": "Segunda, Terça, Quarta, Quinta, Sexta"},
            # Fund II Tarde (Pareadas nas Salas 01 a 07)
            {"Turma": "6º C", "Serie": "6º Ano", "Segmento": "Fund II Tarde", "Turno": "Tarde", "Sala": "Sala 01", "Dias_6_Aula": "Quarta"},
            {"Turma": "6º D", "Serie": "6º Ano", "Segmento": "Fund II Tarde", "Turno": "Tarde", "Sala": "Sala 02", "Dias_6_Aula": "Terça"},
            {"Turma": "7º C", "Serie": "7º Ano", "Segmento": "Fund II Tarde", "Turno": "Tarde", "Sala": "Sala 03", "Dias_6_Aula": "Quinta"},
            {"Turma": "7º D", "Serie": "7º Ano", "Segmento": "Fund II Tarde", "Turno": "Tarde", "Sala": "Sala 04", "Dias_6_Aula": "Terça"},
            {"Turma": "8º D", "Serie": "8º Ano", "Segmento": "Fund II Tarde", "Turno": "Tarde", "Sala": "Sala 06", "Dias_6_Aula": "Terça, Quarta, Quinta"},
            {"Turma": "9º C", "Serie": "9º Ano", "Segmento": "Fund II Tarde", "Turno": "Tarde", "Sala": "Sala 05", "Dias_6_Aula": "Terça, Quarta, Quinta"},
            {"Turma": "9º D", "Serie": "9º Ano", "Segmento": "Fund II Tarde", "Turno": "Tarde", "Sala": "Sala 07", "Dias_6_Aula": "Terça, Quarta, Quinta"},
        ]
        st.session_state.turmas_df = pd.DataFrame(dados_turmas)

    if "professores_df" not in st.session_state:
        st.session_state.professores_df = pd.DataFrame([
            {"Professor": p, "Bloqueio_Manha": False, "Bloqueio_Tarde": False, "Max_Aulas_Dia": 6, "Observacoes": ""}
            for p in LISTA_PROFESSORES_PILOTO
        ])

    if "matriz_df" not in st.session_state:
        # Matriz inicial pré-carregada com exemplos reais para demonstração e edição imediata
        matriz_exemplo = [
            {"Turma": "6º A", "Disciplina": "MAT", "Professor": "Patrícia", "Aulas_Semana": 5},
            {"Turma": "6º A", "Disciplina": "POR", "Professor": "Fernanda", "Aulas_Semana": 5},
            {"Turma": "6º A", "Disciplina": "ING", "Professor": "Alessandra", "Aulas_Semana": 3},
            {"Turma": "6º A", "Disciplina": "DG",  "Professor": "Patrícia", "Aulas_Semana": 1},
            {"Turma": "6º A", "Disciplina": "HIS", "Professor": "Alexandre Rosa", "Aulas_Semana": 3},
            {"Turma": "6º A", "Disciplina": "GEO", "Professor": "Atualpa", "Aulas_Semana": 3},
            {"Turma": "6º A", "Disciplina": "CIE", "Professor": "Catharina", "Aulas_Semana": 3},
            {"Turma": "6º A", "Disciplina": "ART", "Professor": "Beatriz Santos", "Aulas_Semana": 1},
            {"Turma": "6º A", "Disciplina": "EDF", "Professor": "Edson", "Aulas_Semana": 2},
            {"Turma": "6º B", "Disciplina": "MAT", "Professor": "Patrícia", "Aulas_Semana": 5},
            {"Turma": "6º B", "Disciplina": "POR", "Professor": "Fernanda", "Aulas_Semana": 5},
            {"Turma": "6º B", "Disciplina": "ING", "Professor": "Alessandra", "Aulas_Semana": 3},
            {"Turma": "6º B", "Disciplina": "HIS", "Professor": "Alexandre Rosa", "Aulas_Semana": 3},
            {"Turma": "6º B", "Disciplina": "GEO", "Professor": "Atualpa", "Aulas_Semana": 3},
            {"Turma": "6º B", "Disciplina": "CIE", "Professor": "Catharina", "Aulas_Semana": 3},
            {"Turma": "6º C", "Disciplina": "MAT", "Professor": "Luciana", "Aulas_Semana": 5},
            {"Turma": "6º C", "Disciplina": "POR", "Professor": "Fernanda", "Aulas_Semana": 5},
            {"Turma": "6º C", "Disciplina": "ING", "Professor": "Alessandra", "Aulas_Semana": 3},
            {"Turma": "6º C", "Disciplina": "DG",  "Professor": "Priscila", "Aulas_Semana": 1},
            {"Turma": "1ª A", "Disciplina": "RED", "Professor": "Maria de Jesus", "Aulas_Semana": 2},
            {"Turma": "1ª A", "Disciplina": "GRA", "Professor": "Elaine", "Aulas_Semana": 3},
            {"Turma": "1ª A", "Disciplina": "MAT", "Professor": "Cláudio", "Aulas_Semana": 4},
            {"Turma": "1ª A", "Disciplina": "FIS", "Professor": "Mayco", "Aulas_Semana": 3},
            {"Turma": "1ª A", "Disciplina": "QUI", "Professor": "Aníbal", "Aulas_Semana": 3},
        ]
        st.session_state.matriz_df = pd.DataFrame(matriz_exemplo)

    if "plantoes_df" not in st.session_state:
        st.session_state.plantoes_df = pd.DataFrame([
            # Exemplos reais fornecidos
            {"Publico": "6º Ano (Manhã)", "Series_Atendidas": "6º Ano", "Disciplina": "DG",  "Professor": "Patrícia",       "Dia": "Terça",  "Inicio": "09:20", "Fim": "10:10"},
            {"Publico": "6º Ano (Manhã)", "Series_Atendidas": "6º Ano", "Disciplina": "ING", "Professor": "Alessandra",     "Dia": "Quarta", "Inicio": "08:10", "Fim": "09:00"},
            {"Publico": "6º Ano (Manhã)", "Series_Atendidas": "6º Ano", "Disciplina": "POR", "Professor": "Fernanda",       "Dia": "Terça",  "Inicio": "08:10", "Fim": "09:00"},
            {"Publico": "6º Ano (Manhã)", "Series_Atendidas": "6º Ano", "Disciplina": "MAT", "Professor": "Patrícia",       "Dia": "Quinta", "Inicio": "10:10", "Fim": "11:00"},
            {"Publico": "6º Ano (Tarde)", "Series_Atendidas": "6º Ano", "Disciplina": "DG",  "Professor": "Priscila",       "Dia": "Terça",  "Inicio": "16:10", "Fim": "17:00"},
            {"Publico": "6º Ano (Tarde)", "Series_Atendidas": "6º Ano", "Disciplina": "ING", "Professor": "Alessandra",     "Dia": "Quinta", "Inicio": "14:10", "Fim": "15:00"},
            {"Publico": "6º Ano (Tarde)", "Series_Atendidas": "6º Ano", "Disciplina": "POR", "Professor": "Fernanda",       "Dia": "Quinta", "Inicio": "15:00", "Fim": "15:50"},
            {"Publico": "6º Ano (Tarde)", "Series_Atendidas": "6º Ano", "Disciplina": "MAT", "Professor": "Luciana",        "Dia": "Terça",  "Inicio": "15:00", "Fim": "15:50"},
            {"Publico": "Médio (Tarde)",  "Series_Atendidas": "1ª Série EM, 2ª Série EM, 3ª Série EM", "Disciplina": "RED", "Professor": "Maria de Jesus", "Dia": "Terça",  "Inicio": "14:10", "Fim": "15:00"},
            {"Publico": "Médio (Tarde)",  "Series_Atendidas": "1ª Série EM, 2ª Série EM, 3ª Série EM", "Disciplina": "GRA", "Professor": "Elaine",         "Dia": "Quinta", "Inicio": "16:10", "Fim": "17:00"},
        ])

    if "escolinhas_df" not in st.session_state:
        st.session_state.escolinhas_df = pd.DataFrame([
            {"Codigo": "SD-DA01",  "Modalidade": "Dança",         "Unidade": "Sede",           "Professor": "Kamila",       "Dia": "Terça",  "Inicio": "11:50", "Fim": "12:40", "Duracao": "50 min", "Vagas": 25, "Publico": "Fund II Manhã"},
            {"Codigo": "SD-TE01",  "Modalidade": "Teatro",        "Unidade": "Sede",           "Professor": "Nando",        "Dia": "Quarta", "Inicio": "17:50", "Fim": "18:40", "Duracao": "50 min", "Vagas": 30, "Publico": "Fund II Tarde"},
            {"Codigo": "SD-FUT02", "Modalidade": "Futsal",        "Unidade": "Sede",           "Professor": "Gilmar Júnior","Dia": "Quinta", "Inicio": "17:00", "Fim": "18:40", "Duracao": "1h40",   "Vagas": 24, "Publico": "Geral"},
            {"Codigo": "CS-VO01",  "Modalidade": "Voleibol",      "Unidade": "Colégio Social", "Professor": "Edson",        "Dia": "Sexta",  "Inicio": "17:00", "Fim": "18:40", "Duracao": "1h40",   "Vagas": 24, "Publico": "Geral"},
        ])

    if "inscritos_escolinhas_df" not in st.session_state:
        st.session_state.inscritos_escolinhas_df = pd.DataFrame(columns=["Carimbo", "Aluno", "Turma", "Codigo_Escolhido"])

    if "grade_gerada_df" not in st.session_state:
        st.session_state.grade_gerada_df = pd.DataFrame()
        st.session_state.ultima_geracao = None

init_session_state()

# ==============================================================================
# 2. ESTILO CSS WHITE LABEL DINÂMICO
# ==============================================================================
b = st.session_state.brand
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
def obter_slots_ativos_turma(row_turma):
    """Retorna todos os slots (Dia, Aula, Inicio, Fim, Min_Ini, Min_Fim) válidos da turma."""
    seg = row_turma["Segmento"]
    dias_6 = [d.strip() for d in str(row_turma["Dias_6_Aula"]).split(",") if d.strip()]
    slots = []
    for dia in DIAS_SEMANA:
        for s in SLOTS_DEFINICAO[seg]:
            if s["aula"] == "6ª Aula" and dia not in dias_6:
                continue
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
                "Min_Fim": time_to_min(s["fim"])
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
                # Verifica choque de professor
                if p1["Professor"] == p2["Professor"]:
                    conflitos.append(
                        f"Choque de Professor ({p1['Professor']}) na {p1['Dia']}: "
                        f"{p1['Disciplina']} ({p1['Inicio']}-{p1['Fim']}) x {p2['Disciplina']} ({p2['Inicio']}-{p2['Fim']})."
                    )
                # Verifica mesma série atendida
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
    resumo = {p: {"Regular": 0, "Plantoes": 0, "Escolinhas": 0} for p in profs}

    for _, r in st.session_state.matriz_df.iterrows():
        p = r["Professor"]
        if p in resumo:
            resumo[p]["Regular"] += int(r["Aulas_Semana"])

    for _, r in st.session_state.plantoes_df.iterrows():
        p = r["Professor"]
        if p in resumo:
            resumo[p]["Plantoes"] += 1

    for _, r in st.session_state.escolinhas_df.iterrows():
        p = r["Professor"]
        if p in resumo:
            qtd = 2 if r["Duracao"] == "1h40" else 1
            resumo[p]["Escolinhas"] += qtd

    lista = []
    for p, vals in resumo.items():
        total = vals["Regular"] + vals["Plantoes"] + vals["Escolinhas"]
        lista.append({
            "Professor": p,
            "Aulas Regulares": vals["Regular"],
            "Plantões": vals["Plantoes"],
            "Escolinhas (tempos)": vals["Escolinhas"],
            "Carga Total Semanal": total
        })
    return pd.DataFrame(lista)

def gerar_grade_ortools():
    """Solver CP-SAT com Relógio Único (cruzamento exato de minutos entre turnos/intervalos)."""
    model = cp_model.CpModel()
    turmas_df = st.session_state.turmas_df
    matriz_df = st.session_state.matriz_df
    profs_df = st.session_state.professores_df.set_index("Professor")
    plantoes_df = st.session_state.plantoes_df
    escolinhas_df = st.session_state.escolinhas_df

    # 1. Mapear slots disponíveis por turma
    slots_por_turma = {}
    for _, row in turmas_df.iterrows():
        slots_por_turma[row["Turma"]] = obter_slots_ativos_turma(row)

    # 2. Mapear compromissos fixos dos professores (Plantões + Escolinhas) em minutos
    compromissos_prof = {p: [] for p in profs_df.index}
    for _, r in plantoes_df.iterrows():
        p = r["Professor"]
        if p in compromissos_prof:
            compromissos_prof[p].append((r["Dia"], time_to_min(r["Inicio"]), time_to_min(r["Fim"])))
    for _, r in escolinhas_df.iterrows():
        p = r["Professor"]
        if p in compromissos_prof:
            compromissos_prof[p].append((r["Dia"], time_to_min(r["Inicio"]), time_to_min(r["Fim"])))

    # 3. Criar variáveis booleanas x[(idx_matriz, idx_slot)]
    x = {}
    alocacoes_por_turma_slot = {}
    alocacoes_por_prof = {p: [] for p in profs_df.index}

    for m_idx, m_row in matriz_df.iterrows():
        turma = m_row["Turma"]
        prof = m_row["Professor"]
        qtd_aulas = int(m_row["Aulas_Semana"])
        if turma not in slots_por_turma or qtd_aulas <= 0:
            continue

        t_slots = slots_por_turma[turma]
        vars_desta_linha = []

        for s_idx, slot in enumerate(t_slots):
            # Verifica bloqueio de turno do professor
            if prof in profs_df.index:
                if slot["Turno"] == "Manhã" and profs_df.loc[prof, "Bloqueio_Manha"]:
                    continue
                if slot["Turno"] == "Tarde" and profs_df.loc[prof, "Bloqueio_Tarde"]:
                    continue

            # Verifica choque com Plantão ou Escolinha do professor no Relógio Único
            choque_fixo = False
            for (c_dia, c_ini, c_fim) in compromissos_prof.get(prof, []):
                if c_dia == slot["Dia"] and intervals_overlap(slot["Min_Ini"], slot["Min_Fim"], c_ini, c_fim):
                    choque_fixo = True
                    break
            if choque_fixo:
                continue

            var = model.NewBoolVar(f"x_{m_idx}_{s_idx}")
            x[(m_idx, s_idx)] = var
            vars_desta_linha.append(var)

            alocacoes_por_turma_slot.setdefault((turma, s_idx), []).append(var)
            if prof in alocacoes_por_prof:
                alocacoes_por_prof[prof].append((slot, var))

        # Exigir cumprimento da carga semanal da disciplina na turma
        if len(vars_desta_linha) < qtd_aulas:
            return None, f"Impossível alocar {m_row['Disciplina']} ({prof}) na {turma}: precisa de {qtd_aulas} aulas, mas só há {len(vars_desta_linha)} horários livres compatíveis."
        model.Add(sum(vars_desta_linha) == qtd_aulas)

    # 4. Restrição: No máximo 1 aula por slot em cada turma
    for (turma, s_idx), v_list in alocacoes_por_turma_slot.items():
        model.Add(sum(v_list) <= 1)

    # 5. Restrição de Relógio Único para Professores (cruzamento exato de minutos)
    for prof, lista_slot_var in alocacoes_por_prof.items():
        n = len(lista_slot_var)
        for i in range(n):
            slot1, var1 = lista_slot_var[i]
            for j in range(i + 1, n):
                slot2, var2 = lista_slot_var[j]
                if slot1["Dia"] == slot2["Dia"]:
                    if intervals_overlap(slot1["Min_Ini"], slot1["Min_Fim"], slot2["Min_Ini"], slot2["Min_Fim"]):
                        model.Add(var1 + var2 <= 1)

        # Limite diário de aulas do professor
        if prof in profs_df.index:
            max_dia = int(profs_df.loc[prof, "Max_Aulas_Dia"])
            for dia in DIAS_SEMANA:
                vars_dia = [v for (sl, v) in lista_slot_var if sl["Dia"] == dia]
                if vars_dia:
                    model.Add(sum(vars_dia) <= max_dia)

    # 6. Resolver
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 15.0
    status = solver.Solve(model)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, "O otimizador não encontrou combinação sem choques. Verifique bloqueios de turno ou excesso de carga."

    # Montar DataFrame resultado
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

    return pd.DataFrame(resultado), "Grade gerada com sucesso pelo motor matemático (0 choques de relógio)."

# ==============================================================================
# 4. GERADOR DE PDF A4 DUPLO PARA PORTAS DAS SALAS (MANHÃ + TARDE)
# ==============================================================================
def hex_to_rgb(hex_color):
    hex_color = hex_color.lstrip("#")
    return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))

class PDFPortaSala(FPDF):
    def __init__(self, brand_cfg):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.brand = brand_cfg
        self.c_prim = hex_to_rgb(brand_cfg["cor_primaria"])
        self.c_sec = hex_to_rgb(brand_cfg["cor_secundaria"])
        self.c_dest = hex_to_rgb(brand_cfg["cor_destaque"])

    def desenhar_cabecalho_institucional(self, sala_nome):
        # Faixa superior primária
        self.set_fill_color(*self.c_prim)
        self.rect(10, 8, 190, 20, style="F")
        # Filete destaque
        self.set_fill_color(*self.c_dest)
        self.rect(10, 28, 190, 2, style="F")

        # Logo se existir
        x_text = 14
        if self.brand.get("logo_bytes"):
            try:
                img_stream = io.BytesIO(self.brand["logo_bytes"])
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

        # Badge da Sala à direita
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

        # Barra de título do turno
        self.set_fill_color(*self.c_sec)
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 10)
        self.cell(190, 8, f"  {titulo_turno.upper()}  |  TURMA: {turma_nome} ({seg})", border=0, ln=True, fill=True)

        # Cabeçalho da tabela
        col_widths = [28, 32.4, 32.4, 32.4, 32.4, 32.4]
        headers = ["Horário"] + DIAS_SEMANA
        self.set_x(10)
        self.set_fill_color(230, 230, 230)
        self.set_text_color(20, 20, 20)
        self.set_font("Helvetica", "B", 8.5)
        for w, h in zip(col_widths, headers):
            self.cell(w, 7, h, border=1, align="C", fill=True)
        self.ln()

        # Linhas de aulas
        slots_seg = SLOTS_DEFINICAO[seg]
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

                if aula_lbl == "6ª Aula" and dia not in dias_6:
                    self.set_fill_color(235, 235, 235)
                    self.set_text_color(130, 130, 130)
                    self.set_font("Helvetica", "I", 7.5)
                    self.cell(col_widths[idx_d + 1], 15, "Saída", border=1, align="C", fill=True)
                else:
                    # Busca disciplina na grade gerada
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
    pdf = PDFPortaSala(st.session_state.brand)
    turmas_df = st.session_state.turmas_df
    grade_df = st.session_state.grade_gerada_df

    for sala in salas_selecionadas:
        pdf.add_page()
        pdf.desenhar_cabecalho_institucional(sala)

        t_manha = turmas_df[(turmas_df["Sala"] == sala) & (turmas_df["Turno"] == "Manhã")]
        row_m = t_manha.iloc[0] if not t_manha.empty else None

        t_tarde = turmas_df[(turmas_df["Sala"] == sala) & (turmas_df["Turno"] == "Tarde")]
        row_t = t_tarde.iloc[0] if not t_tarde.empty else None

        # Bloco Superior: Manhã
        pdf.desenhar_bloco_turno(35, "Turno Matutino (Manhã)", row_m, grade_df)

        # Linha pontilhada divisória no meio da folha A4
        pdf.set_draw_color(180, 180, 180)
        pdf.line(10, 152, 200, 152)

        # Bloco Inferior: Tarde
        pdf.desenhar_bloco_turno(158, "Turno Vespertino (Tarde)", row_t, grade_df)

        # Rodapé
        pdf.set_xy(10, 282)
        pdf.set_font("Helvetica", "I", 7.5)
        pdf.set_text_color(110, 110, 110)
        pdf.cell(190, 5, f"Documento gerado em {datetime.now().strftime('%d/%m/%Y %H:%M')} • Quadro Oficial de Porta de Sala", align="R")

    return bytes(pdf.output())

# ==============================================================================
# 5. CABEÇALHO PRINCIPAL E NAVEGAÇÃO LATERAL (7 MÓDULOS)
# ==============================================================================
col_logo, col_title = st.columns([1, 6])
with col_logo:
    if st.session_state.brand["logo_bytes"]:
        st.image(st.session_state.brand["logo_bytes"], width=95)
    else:
        st.markdown(f"<div style='background:{b['cor_primaria']};color:{b['cor_destaque']};padding:18px;border-radius:10px;text-align:center;font-weight:bold;font-size:1.3rem;'>LOGO</div>", unsafe_allow_html=True)

with col_title:
    st.markdown(f"""
    <div class="header-box">
        <h1>{b['escola_nome']}</h1>
        <p>{b['subtitulo']} &nbsp;|&nbsp; <span class="badge-destaque">{b['plano']}</span></p>
    </div>
    """, unsafe_allow_html=True)

with st.sidebar:
    st.markdown("### 🧭 Módulos do Sistema")
    modulo = st.radio(
        "Selecione a etapa:",
        [
            "1. Identidade Visual (White Label)",
            "2. Turmas e Salas Físicas",
            "3. Professores e Carga Horária",
            "4. Plantões Pedagógicos",
            "5. Escolinhas e Google Forms",
            "6. Grade Regular (Motor + Trava)",
            "7. Impressão Portas das Salas (PDF)"
        ]
    )
    st.divider()
    st.caption("🔒 **Status da Assinatura:** Ativa")
    st.caption("🕒 **Relógio Único:** 07:20 às 18:40 (Cruzamento exato de intervalos).")

# ==============================================================================
# MÓDULO 1: IDENTIDADE VISUAL (WHITE LABEL)
# ==============================================================================
if modulo == "1. Identidade Visual (White Label)":
    st.subheader("🎨 Configuração Institucional White Label")
    st.write("Personalize a logomarca, o cabeçalho e a paleta de 3 cores que serão aplicados em toda a plataforma e nos PDFs das portas das salas.")

    c1, c2 = st.columns([2, 1])
    with c1:
        novo_nome = st.text_input("Nome da Instituição / Unidade:", value=st.session_state.brand["escola_nome"])
        novo_sub = st.text_input("Subtítulo do Cabeçalho:", value=st.session_state.brand["subtitulo"])

        cc1, cc2, cc3 = st.columns(3)
        with cc1:
            c_prim = st.color_picker("Cor Primária", value=st.session_state.brand["cor_primaria"])
        with cc2:
            c_sec = st.color_picker("Cor Secundária", value=st.session_state.brand["cor_secundaria"])
        with cc3:
            c_dest = st.color_picker("Cor Destaque", value=st.session_state.brand["cor_destaque"])

    with c2:
        logo_up = st.file_uploader("Logomarca da Escola (PNG ou JPG)", type=["png", "jpg", "jpeg"])
        if logo_up is not None:
            st.session_state.brand["logo_bytes"] = logo_up.read()
            st.image(st.session_state.brand["logo_bytes"], width=140, caption="Pré-visualização")

    if st.button("💾 Salvar Identidade Visual", type="primary"):
        st.session_state.brand["escola_nome"] = novo_nome
        st.session_state.brand["subtitulo"] = novo_sub
        st.session_state.brand["cor_primaria"] = c_prim
        st.session_state.brand["cor_secundaria"] = c_sec
        st.session_state.brand["cor_destaque"] = c_dest
        st.success("Identidade visual atualizada com sucesso!")
        st.rerun()

# ==============================================================================
# MÓDULO 2: TURMAS E SALAS FÍSICAS
# ==============================================================================
elif modulo == "2. Turmas e Salas Físicas":
    st.subheader("🏫 Estrutura de Turmas, Turnos e Salas Físicas (Sala 01 a Sala 20)")
    st.info("Edite diretamente na tabela abaixo o vínculo de cada turma com sua sala física e os dias em que há 6ª aula (estendida).")

    turmas_editadas = st.data_editor(
        st.session_state.turmas_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "Segmento": st.column_config.SelectboxColumn("Segmento", options=["Fund II Manhã", "Médio Manhã", "Fund II Tarde"], required=True),
            "Turno": st.column_config.SelectboxColumn("Turno", options=["Manhã", "Tarde"], required=True),
            "Sala": st.column_config.SelectboxColumn("Sala Física", options=[f"Sala {i:02d}" for i in range(1, 26)], required=True),
        }
    )
    if st.button("💾 Salvar Estrutura de Turmas e Salas", type="primary"):
        st.session_state.turmas_df = turmas_editadas
        st.success("Turmas e salas físicas salvas!")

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
elif modulo == "3. Professores e Carga Horária":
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
            st.success("Cadastro docente atualizado!")

    with tab_carga:
        df_carga = calcular_carga_total_professores()
        st.dataframe(df_carga, use_container_width=True, hide_index=True)

# ==============================================================================
# MÓDULO 4: PLANTÕES PEDAGÓGICOS
# ==============================================================================
elif modulo == "4. Plantões Pedagógicos":
    st.subheader("📚 Plantões Pedagógicos (Acompanhamento o Ano Inteiro)")
    st.markdown("""
    - **Regra de Ouro:** Dois plantões que atendam a **mesma série** nunca podem ocorrer no mesmo dia e horário (permite que o aluno faça sequência de plantões).
    - **Bloqueio Automático:** O professor escalado no plantão fica automaticamente indisponível para aulas regulares nesse horário (Relógio Único).
    """)

    plantoes_editados = st.data_editor(
        st.session_state.plantoes_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "Dia": st.column_config.SelectboxColumn("Dia", options=DIAS_SEMANA, required=True),
            "Professor": st.column_config.SelectboxColumn("Professor", options=st.session_state.professores_df["Professor"].tolist(), required=True),
        }
    )

    conflitos = validar_conflitos_plantoes(plantoes_editados)
    if conflitos:
        for c in conflitos:
            st.error(f"⚠️ {c}")
    else:
        st.success("✅ Nenhuma colisão de série ou de professor detectada nos plantões.")

    if st.button("💾 Salvar Plantões Pedagógicos", type="primary", disabled=bool(conflitos)):
        st.session_state.plantoes_df = plantoes_editados
        st.success("Plantões salvos e sincronizados com o Relógio Único!")

# ==============================================================================
# MÓDULO 5: ESCOLINHAS / OFICINAS E GOOGLE FORMS
# ==============================================================================
elif modulo == "5. Escolinhas e Google Forms":
    st.subheader("⚽ Escolinhas, Oficinas e Integração com Google Forms")

    esc_editadas = st.data_editor(
        st.session_state.escolinhas_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "Unidade": st.column_config.SelectboxColumn("Unidade", options=["Sede", "Colégio Social"], required=True),
            "Dia": st.column_config.SelectboxColumn("Dia", options=DIAS_SEMANA, required=True),
            "Duracao": st.column_config.SelectboxColumn("Duração", options=["50 min", "1h40"], required=True),
            "Professor": st.column_config.SelectboxColumn("Professor", options=st.session_state.professores_df["Professor"].tolist(), required=True),
        }
    )
    if st.button("💾 Salvar Escolinhas / Oficinas", type="primary"):
        st.session_state.escolinhas_df = esc_editadas
        st.success("Escolinhas atualizadas!")

    st.divider()
    c_form, c_imp = st.columns(2)

    with c_form:
        st.markdown("#### 📋 Texto Pronto para Colar no Google Forms")
        st.caption("Copie as opções padronizadas abaixo e cole na pergunta de múltipla escolha do seu formulário:")
        linhas_forms = []
        for _, r in st.session_state.escolinhas_df.iterrows():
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
                st.success(f"Importados {len(df_up)} registros com sucesso!")
            except Exception as e:
                st.error(f"Erro ao ler arquivo: {e}")

        if not st.session_state.inscritos_escolinhas_df.empty:
            st.dataframe(st.session_state.inscritos_escolinhas_df.head(10), use_container_width=True)

# ==============================================================================
# MÓDULO 6: GRADE REGULAR COM TRAVA DE SEGURANÇA
# ==============================================================================
elif modulo == "6. Grade Regular (Motor + Trava)":
    st.subheader("⚙️ Matriz Curricular e Geração da Grade Regular")

    st.markdown("#### 1. Matriz de Aulas por Turma e Professor")
    st.caption("Adicione ou edite as disciplinas e a quantidade de aulas semanais de cada turma.")
    matriz_editada = st.data_editor(
        st.session_state.matriz_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "Turma": st.column_config.SelectboxColumn("Turma", options=st.session_state.turmas_df["Turma"].tolist(), required=True),
            "Professor": st.column_config.SelectboxColumn("Professor", options=st.session_state.professores_df["Professor"].tolist(), required=True),
            "Aulas_Semana": st.column_config.NumberColumn("Aulas/Semana", min_value=1, max_value=10, step=1, required=True),
        }
    )
    if st.button("💾 Salvar Alterações na Matriz"):
        st.session_state.matriz_df = matriz_editada
        st.success("Matriz curricular salva!")

    st.divider()
    st.markdown("#### 2. Trava de Segurança do Motor de Cálculo")
    st.warning("🔒 **Proteção Ativa:** O sistema nunca recalcula a grade automaticamente ao abrir ou navegar pelas abas. Para gerar ou sobrescrever a grade oficial, marque a confirmação abaixo e clique no botão.")

    confirmar_calculo = st.checkbox("Confirmo que desejo executar o motor matemático e substituir a grade atual.")

    if st.button("🚀 Gerar Grade Horária Oficial Agora", type="primary", disabled=not confirmar_calculo):
        with st.spinner("Calculando combinações sem choque no Relógio Único (07:20 - 18:40)..."):
            df_res, msg = gerar_grade_ortools()
            if df_res is not None:
                st.session_state.grade_gerada_df = df_res
                st.session_state.ultima_geracao = datetime.now().strftime("%d/%m/%Y às %H:%M:%S")
                st.success(msg)
            else:
                st.error(msg)

    if not st.session_state.grade_gerada_df.empty:
        st.markdown(f"#### 📅 Grade Oficial Ativa (Gerada em: {st.session_state.ultima_geracao})")
        turma_filtro = st.selectbox("Visualizar grade da turma:", ["Todas"] + st.session_state.turmas_df["Turma"].tolist())
        df_view = st.session_state.grade_gerada_df
        if turma_filtro != "Todas":
            df_view = df_view[df_view["Turma"] == turma_filtro]
        st.dataframe(df_view, use_container_width=True, hide_index=True)

# ==============================================================================
# MÓDULO 7: IMPRESSÃO DUPLA PARA PORTAS DAS SALAS (PDF)
# ==============================================================================
elif modulo == "7. Impressão Portas das Salas (PDF)":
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
