import streamlit as st
import pandas as pd
from ortools.sat.python import cp_model
from fpdf import FPDF
import io
import os
import json
import base64
from datetime import datetime

# ==============================================================================
# 1. CONFIGURAÇÃO DA PÁGINA E ESTADO INICIAL (SESSION STATE)
# ==============================================================================
# GATILHO DE CUSTOMIZAÇÃO FUTURA (PARA QUEM FOR OPERAR / EXPANDIR O SISTEMA)
# ==============================================================================
# Como usar este gatilho sem perder o que já foi implementado:
# 1. Identidade White Label: edite `st.session_state.brand` em `init_session_state()`
#    ou preencha direto na tela "1. Identidade Visual (White Label)".
# 2. Dados iniciais vazios vs. modelo: altere `MODO_INICIAL_VAZIO = True` abaixo
#    se quiser que uma nova empresa comece com tabelas zeradas, mantendo `False`
#    para preservar os dados de exemplo/piloto já configurados.
# 3. Novas regras ou integrações: adicione funções auxiliares acima de
#    `init_session_state()` e conecte no menu lateral ou no `salvar_em_disco()`.
MODO_INICIAL_VAZIO = False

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
    "Patrícia", "Patrícia Lamana", "Alexandre Rosa", "Atualpa", "Luciana", "Cláudio", "Mayco", "Aníbal",
    "Catharina", "Fernanda", "Carolina", "Beatriz Santos", "Amanda", "André", "Gerusa",
    "Elaine", "Maria de Jesus", "Clébia", "Cristiane", "Renato", "Érick", "Edson",
    "Gabriel", "Fábio", "Estanislau", "Felipe Augusto", "Edgar", "Lester", "Priscila",
    "Alessandra", "Beatriz", "Adriana", "Lívia", "Fabiano", "Djalma", "Aguinelo",
    "Edilson", "Vivianne", "Márcio Lima", "Edvan", "Luiz Gustavo", "Tainá",
    "Henrique e Rodrigo", "Muryllo", "Alexandre Simeão", "Moisés", "Tayara",
    "Gilmar Júnior", "Kamila", "Nando", "Rodrigo", "Rodrigo Vieira", "Isabela", "Strawinsky", "Ítalo",
    "Dâmia", "Fabrício", "Jorge", "Não informado"
]

def init_session_state():
    if "brand" not in st.session_state:
        st.session_state.brand = {
            "escola_nome": "",
            "subtitulo": "",
            "cor_primaria": "#1F3A5F",
            "cor_secundaria": "#2E5B88",
            "cor_destaque": "#F2B705",
            "logo_bytes": None,
            "licenca_ativa": True,
            "plano": ""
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
            {"Codigo": "SD-DA01", "Modalidade": "Dança (Teatro Musical)", "Unidade": "Colégio Social", "Professor": "Patrícia Lamana", "Dia": "Quinta", "Inicio": "09:40", "Fim": "11:20", "Duracao": "1h40", "Vagas": 12, "Publico": "6º ao 9º ano (Vesp)"},
            {"Codigo": "SD-DA02", "Modalidade": "Dança (Teatro Musical)", "Unidade": "Colégio Social", "Professor": "Patrícia Lamana", "Dia": "Quinta", "Inicio": "16:00", "Fim": "17:40", "Duracao": "1h40", "Vagas": 12, "Publico": "6º ao 8º ano (Mat)"},
            {"Codigo": "SD-DA03", "Modalidade": "Dança (Teatro Musical)", "Unidade": "Colégio Social", "Professor": "Patrícia Lamana", "Dia": "Quinta", "Inicio": "14:00", "Fim": "15:40", "Duracao": "1h40", "Vagas": 12, "Publico": "9º ano ao EM (Mat)"},
            {"Codigo": "SD-TE01", "Modalidade": "Teatro", "Unidade": "Colégio Social", "Professor": "Nando", "Dia": "Quinta", "Inicio": "08:00", "Fim": "09:40", "Duracao": "1h40", "Vagas": 20, "Publico": "6º e 7º ano (Vesp)"},
            {"Codigo": "SD-TE02", "Modalidade": "Teatro", "Unidade": "Colégio Social", "Professor": "Nando", "Dia": "Quinta", "Inicio": "10:00", "Fim": "11:40", "Duracao": "1h40", "Vagas": 20, "Publico": "8º e 9º ano (Vesp)"},
            {"Codigo": "SD-TE03", "Modalidade": "Teatro", "Unidade": "Colégio Social", "Professor": "Nando", "Dia": "Quinta", "Inicio": "14:00", "Fim": "15:40", "Duracao": "1h40", "Vagas": 20, "Publico": "6º e 7º ano (Mat)"},
            {"Codigo": "SD-TE04", "Modalidade": "Teatro", "Unidade": "Colégio Social", "Professor": "Nando", "Dia": "Quinta", "Inicio": "16:00", "Fim": "17:40", "Duracao": "1h40", "Vagas": 20, "Publico": "8º e 9º ano (Mat)"},
            {"Codigo": "SD-TE05", "Modalidade": "Teatro", "Unidade": "Colégio Social", "Professor": "Nando", "Dia": "Quinta", "Inicio": "16:00", "Fim": "17:40", "Duracao": "1h40", "Vagas": 20, "Publico": "Ensino Médio (Mat)"},
            {"Codigo": "SD-VIO01", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Quarta",  "Inicio": "07:30", "Fim": "08:20", "Duracao": "50 min", "Vagas": 8, "Publico": "6º ao 9º Iniciante"},
            {"Codigo": "SD-VIO02", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Quarta",  "Inicio": "08:20", "Fim": "09:10", "Duracao": "50 min", "Vagas": 8, "Publico": "6º ao 9º Interm."},
            {"Codigo": "SD-VIO03", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Quarta",  "Inicio": "11:10", "Fim": "12:00", "Duracao": "50 min", "Vagas": 8, "Publico": "6º ao 9º Avançado"},
            {"Codigo": "SD-VIO04", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Quarta",  "Inicio": "15:10", "Fim": "16:00", "Duracao": "50 min", "Vagas": 8, "Publico": "6º ao 9º Iniciante"},
            {"Codigo": "SD-VIO05", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Quarta",  "Inicio": "13:30", "Fim": "14:20", "Duracao": "50 min", "Vagas": 8, "Publico": "6º ao 9º Interm."},
            {"Codigo": "SD-VIO06", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Segunda", "Inicio": "13:45", "Fim": "14:35", "Duracao": "50 min", "Vagas": 8, "Publico": "6º ao 9º Avançado"},
            {"Codigo": "SD-VIO07", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Segunda", "Inicio": "14:35", "Fim": "15:25", "Duracao": "50 min", "Vagas": 8, "Publico": "EM Iniciante"},
            {"Codigo": "SD-VIO08", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Quarta",  "Inicio": "14:20", "Fim": "15:10", "Duracao": "50 min", "Vagas": 8, "Publico": "EM Interm."},
            {"Codigo": "SD-VIO09", "Modalidade": "Violão", "Unidade": "Sede", "Professor": "Fabrício", "Dia": "Segunda", "Inicio": "17:25", "Fim": "18:15", "Duracao": "50 min", "Vagas": 8, "Publico": "EM Avançado"},
            {"Codigo": "SD-CAP01", "Modalidade": "Capoeira", "Unidade": "Sede", "Professor": "Não informado", "Dia": "Quarta", "Inicio": "10:30", "Fim": "11:20", "Duracao": "50 min", "Vagas": 15, "Publico": "11 a 17 anos (Vesp)"},
            {"Codigo": "SD-CAP02", "Modalidade": "Capoeira", "Unidade": "Sede", "Professor": "Não informado", "Dia": "Quarta", "Inicio": "14:35", "Fim": "15:25", "Duracao": "50 min", "Vagas": 15, "Publico": "11 a 17 anos (Mat)"},
            {"Codigo": "SD-FUT01", "Modalidade": "Futsal", "Unidade": "Sede", "Professor": "Não informado", "Dia": "Quarta",  "Inicio": "10:10", "Fim": "11:50", "Duracao": "1h40",   "Vagas": 20, "Publico": "6º ao 9º Masc"},
            {"Codigo": "SD-FUT02", "Modalidade": "Futsal", "Unidade": "Sede", "Professor": "Não informado", "Dia": "Segunda", "Inicio": "16:10", "Fim": "17:50", "Duracao": "1h40",   "Vagas": 20, "Publico": "6º ao EM Fem"},
            {"Codigo": "SD-FUT03", "Modalidade": "Futsal", "Unidade": "Sede", "Professor": "Não informado", "Dia": "Terça",   "Inicio": "17:00", "Fim": "17:50", "Duracao": "50 min", "Vagas": 20, "Publico": "6º e 7º Masc (Ter/Qui)"},
            {"Codigo": "SD-FUT04", "Modalidade": "Futsal", "Unidade": "Sede", "Professor": "Não informado", "Dia": "Quarta",  "Inicio": "14:10", "Fim": "15:50", "Duracao": "1h40",   "Vagas": 20, "Publico": "8º e 9º Masc"},
            {"Codigo": "SD-FUT05", "Modalidade": "Futsal", "Unidade": "Sede", "Professor": "Não informado", "Dia": "Quarta",  "Inicio": "16:10", "Fim": "17:50", "Duracao": "1h40",   "Vagas": 20, "Publico": "Ensino Médio Masc"},
            {"Codigo": "SD-GIN01", "Modalidade": "Ginástica Rítmica", "Unidade": "Colégio Social", "Professor": "Dâmia", "Dia": "Quarta",  "Inicio": "09:25", "Fim": "10:15", "Duracao": "50 min", "Vagas": 12, "Publico": "6º e 7º ano (Qua/Sex)"},
            {"Codigo": "SD-GIN02", "Modalidade": "Ginástica Rítmica", "Unidade": "Colégio Social", "Professor": "Dâmia", "Dia": "Segunda", "Inicio": "15:25", "Fim": "16:15", "Duracao": "50 min", "Vagas": 12, "Publico": "6º e 7º ano (Seg/Sex)"},
            {"Codigo": "SD-JIU01", "Modalidade": "Jiu-Jitsu", "Unidade": "Sede",           "Professor": "Jorge", "Dia": "Terça",   "Inicio": "07:30", "Fim": "08:20", "Duracao": "50 min", "Vagas": 30, "Publico": "6º ao 9º ano (Ter/Qui)"},
            {"Codigo": "SD-JIU02", "Modalidade": "Jiu-Jitsu", "Unidade": "Sede",           "Professor": "Jorge", "Dia": "Segunda", "Inicio": "18:00", "Fim": "18:50", "Duracao": "50 min", "Vagas": 30, "Publico": "6º ao 9º ano (Seg/Qua)"},
            {"Codigo": "SD-JIU03", "Modalidade": "Jiu-Jitsu", "Unidade": "Sede",           "Professor": "Jorge", "Dia": "Terça",   "Inicio": "17:30", "Fim": "18:20", "Duracao": "50 min", "Vagas": 30, "Publico": "Ensino Médio (Ter/Qui)"},
            {"Codigo": "SD-JD01",  "Modalidade": "Judô",      "Unidade": "Colégio Social", "Professor": "Jorge", "Dia": "Terça",   "Inicio": "08:30", "Fim": "09:20", "Duracao": "50 min", "Vagas": 30, "Publico": "6º ao 9º ano (Ter/Qui)"},
            {"Codigo": "SD-JD02",  "Modalidade": "Judô",      "Unidade": "Colégio Social", "Professor": "Jorge", "Dia": "Terça",   "Inicio": "16:30", "Fim": "17:20", "Duracao": "50 min", "Vagas": 30, "Publico": "6º ao 9º ano (Ter/Qui)"},
            {"Codigo": "SD-XZ01",  "Modalidade": "Xadrez",    "Unidade": "Sede",           "Professor": "Rodrigo Vieira", "Dia": "Quarta", "Inicio": "09:20", "Fim": "11:00", "Duracao": "1h40", "Vagas": 12, "Publico": "6º ao 9º Misto"},
            {"Codigo": "SD-XZ02",  "Modalidade": "Xadrez",    "Unidade": "Sede",           "Professor": "Rodrigo Vieira", "Dia": "Quarta", "Inicio": "15:20", "Fim": "17:00", "Duracao": "1h40", "Vagas": 12, "Publico": "6º ao 9º Misto"},
        ])

    if "inscritos_escolinhas_df" not in st.session_state:
        st.session_state.inscritos_escolinhas_df = pd.DataFrame(columns=["Carimbo", "Aluno", "Turma", "Codigo_Escolhido"])

    if "grade_gerada_df" not in st.session_state:
        st.session_state.grade_gerada_df = pd.DataFrame()
        st.session_state.ultima_geracao = None

ARQUIVO_PERSISTENCIA = "estado_sistema_horarios.json"

def serializar_estado_json():
    brand_copy = dict(st.session_state.brand)
    if brand_copy.get("logo_bytes") is not None:
        brand_copy["logo_b64"] = base64.b64encode(brand_copy["logo_bytes"]).decode("utf-8")
    else:
        brand_copy["logo_b64"] = None
    brand_copy.pop("logo_bytes", None)
    payload = {
        "brand": brand_copy,
        "turmas_df": st.session_state.turmas_df.to_dict(orient="records"),
        "professores_df": st.session_state.professores_df.to_dict(orient="records"),
        "matriz_df": st.session_state.matriz_df.to_dict(orient="records"),
        "plantoes_df": st.session_state.plantoes_df.to_dict(orient="records"),
        "escolinhas_df": st.session_state.escolinhas_df.to_dict(orient="records"),
        "inscritos_escolinhas_df": st.session_state.inscritos_escolinhas_df.to_dict(orient="records"),
        "grade_gerada_df": st.session_state.grade_gerada_df.to_dict(orient="records"),
        "ultima_geracao": st.session_state.ultima_geracao,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)

def restaurar_estado_json(json_str):
    data = json.loads(json_str)
    if "brand" in data and isinstance(data["brand"], dict):
        b_data = dict(data["brand"])
        logo_b64 = b_data.pop("logo_b64", None)
        b_data["logo_bytes"] = base64.b64decode(logo_b64) if logo_b64 else None
        st.session_state.brand.update(b_data)
    for key in ["turmas_df", "professores_df", "matriz_df", "plantoes_df", "escolinhas_df", "inscritos_escolinhas_df", "grade_gerada_df"]:
        if key in data and isinstance(data[key], list):
            st.session_state[key] = pd.DataFrame(data[key])
    if "ultima_geracao" in data:
        st.session_state.ultima_geracao = data["ultima_geracao"]

def salvar_em_disco():
    try:
        with open(ARQUIVO_PERSISTENCIA, "w", encoding="utf-8") as f:
            f.write(serializar_estado_json())
        return True, f"Salvo em {ARQUIVO_PERSISTENCIA}"
    except Exception as e:
        return False, f"Aviso ao gravar arquivo local: {e}"

def carregar_de_disco_se_existir():
    if os.path.exists(ARQUIVO_PERSISTENCIA) and not st.session_state.get("_carregou_disco"):
        try:
            with open(ARQUIVO_PERSISTENCIA, "r", encoding="utf-8") as f:
                restaurar_estado_json(f.read())
            st.session_state["_carregou_disco"] = True
        except Exception:
            pass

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
        inst = self.brand["escola_nome"].strip() or "Instituicao de Ensino"
        self.cell(0, 6, f"{inst} - {self.titulo_rel}", ln=True)
        self.ln(4)

def gerar_pdf_tabela_bytes(titulo_rel, df):
    pdf = PDFRelatorioGeral(st.session_state.brand, titulo_rel)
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
    for _, row in df.head(120).iterrows():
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
        nome_pdf = self.brand["escola_nome"].strip() or "Instituicao de Ensino"
        sub_pdf = self.brand["subtitulo"].strip()
        self.cell(125, 6, nome_pdf[:55], ln=True)

        self.set_x(x_text)
        self.set_font("Helvetica", "", 9)
        self.cell(125, 5, sub_pdf[:65], ln=False)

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
nome_exibicao = b["escola_nome"].strip() or "Nome da Instituição / Unidade"
sub_exibicao = b["subtitulo"].strip() or "Subtítulo do Cabeçalho"

col_logo, col_title = st.columns([1.45, 5.55], vertical_alignment="center")
with col_logo:
    if st.session_state.brand["logo_bytes"]:
        st.image(st.session_state.brand["logo_bytes"], use_container_width=True)
    else:
        st.markdown(
            f"<div style='background:{b['cor_primaria']};color:{b['cor_destaque']};min-height:92px;display:flex;align-items:center;justify-content:center;border-radius:10px;text-align:center;font-weight:bold;font-size:1.1rem;padding:12px;'>SUA LOGO</div>",
            unsafe_allow_html=True,
        )

with col_title:
    st.markdown(f"""
    <div class="header-box" style="margin-bottom:0; min-height:92px; display:flex; flex-direction:column; justify-content:center;">
        <h1>{nome_exibicao}</h1>
        <p>{sub_exibicao}</p>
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
    st.markdown("### 💾 Backup e Restauração")
    st.caption("Baixe ou restaure um backup `.json` sem precisar mexer no GitHub.")
    st.download_button(
        label="⬇️ Baixar Backup (.json)",
        data=serializar_estado_json().encode("utf-8"),
        file_name=f"backup_horarios_{datetime.now().strftime('%Y%m%d_%H%M')}.json",
        mime="application/json",
        use_container_width=True
    )
    arq_backup = st.file_uploader("Restaurar backup (.json)", type=["json"], key="up_backup_json")
    if arq_backup is not None:
        try:
            restaurar_estado_json(arq_backup.getvalue().decode("utf-8"))
            salvar_em_disco()
            st.success("Backup restaurado com sucesso!")
            st.rerun()
        except Exception as e:
            st.error(f"Erro ao restaurar backup: {e}")
    st.divider()
    st.caption("🕒 **Relógio Único:** 07:20 às 18:40 (Cruzamento exato de intervalos).")

# ==============================================================================
# MÓDULO 1: IDENTIDADE VISUAL (WHITE LABEL)
# ==============================================================================
if modulo == "1. Identidade Visual (White Label)":
    st.subheader("🎨 Configuração Institucional White Label")
    st.write("Personalize a logomarca, o cabeçalho e a paleta de 3 cores que serão aplicados em toda a plataforma e nos PDFs das portas das salas.")

    c1, c2 = st.columns([2, 1])
    with c1:
        novo_nome = st.text_input(
            "Nome da Instituição / Unidade:",
            value=st.session_state.brand["escola_nome"],
            placeholder="Digite o nome da instituição ou unidade"
        )
        novo_sub = st.text_input(
            "Subtítulo do Cabeçalho:",
            value=st.session_state.brand["subtitulo"],
            placeholder="Digite o subtítulo institucional"
        )

        cc1, cc2, cc3 = st.columns(3)
        with cc1:
            c_prim = st.color_picker("Cor Primária", value=st.session_state.brand["cor_primaria"])
        with cc2:
            c_sec = st.color_picker("Cor Secundária", value=st.session_state.brand["cor_secundaria"])
        with cc3:
            c_dest = st.color_picker("Cor Destaque", value=st.session_state.brand["cor_destaque"])

    with c2:
        logo_up = st.file_uploader("Logomarca da Instituição (PNG ou JPG)", type=["png", "jpg", "jpeg"])
        if logo_up is not None:
            st.session_state.brand["logo_bytes"] = logo_up.read()
        if st.session_state.brand["logo_bytes"] is not None:
            st.image(st.session_state.brand["logo_bytes"], use_container_width=True, caption="Pré-visualização proporcional")

    if st.button("💾 Salvar Identidade Visual", type="primary"):
        st.session_state.brand["escola_nome"] = novo_nome
        st.session_state.brand["subtitulo"] = novo_sub
        st.session_state.brand["cor_primaria"] = c_prim
        st.session_state.brand["cor_secundaria"] = c_sec
        st.session_state.brand["cor_destaque"] = c_dest
        _, msg_s = salvar_em_disco()
        st.success(f"Identidade visual atualizada! ({msg_s})")
        st.rerun()

    st.divider()
    with st.expander("🛠️ Gatilho de Padronização para Próximas Empresas / Equipe Técnica"):
        st.markdown("""
        - **Campos em branco prontos:** Nome da instituição, subtítulo e plano já estão padronizados sem `"Hotmart"` e sem texto fixo obrigatório.
        - **Logomarca proporcional:** O cabeçalho já utiliza coluna proporcional com `use_container_width=True` e alinhamento vertical centralizado.
        - **Ponto de extensão no código:** Localize `MODO_INICIAL_VAZIO` e `init_session_state()` no código para definir se novas empresas iniciam com cadastros vazios ou com a base modelo já salva.
        - **Segurança dos dados:** Use **Baixar Backup (.json)** na barra lateral antes de testar novas alterações ou repassar o sistema a outra pessoa.
        """)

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
            _, msg_s = salvar_em_disco()
            st.success(f"Cadastro docente atualizado! ({msg_s})")

    with tab_carga:
        df_carga = calcular_carga_total_professores()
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

    if st.button("💾 Salvar Plantões Pedagógicos", type="primary"):
        st.session_state.plantoes_df = plantoes_editados
        _, msg_s = salvar_em_disco()
        if conflitos:
            st.warning(f"Plantões salvos ({msg_s}), porém ainda há {len(conflitos)} conflito(s) listado(s) acima.")
        else:
            st.success(f"Plantões salvos e sincronizados com o Relógio Único! ({msg_s})")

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
        _, msg_s = salvar_em_disco()
        st.success(f"Escolinhas atualizadas! ({msg_s})")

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
        _, msg_s = salvar_em_disco()
        st.success(f"Matriz curricular salva! ({msg_s})")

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
                _, msg_s = salvar_em_disco()
                st.success(f"{msg} ({msg_s})")
            else:
                st.error(msg)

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
                    "Matriz_Curricular": st.session_state.matriz_df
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
