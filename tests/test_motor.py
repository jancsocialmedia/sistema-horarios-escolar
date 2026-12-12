"""Regression tests for the real app.py solver, without loading UI or school data."""
import ast
from datetime import datetime
import json
import hashlib
import pathlib
import re
import types
import unittest
from collections import Counter
import pandas as pd
from ortools.sat.python import cp_model

ROOT = pathlib.Path(__file__).resolve().parents[1]
NAMES = {
    "time_to_min", "intervals_overlap", "horarios_configurados", "limites_diarios_turma", "obter_slots_ativos_turma",
    "nomes_docentes", "validar_grupos_compartilhados", "resolver_aulas_fixadas",
    "janelas_coordenacao", "conflito_coordenacao", "datas_suspensas",
    "chave_horario_grade", "assinatura_aula", "indexar_grade_comparacao",
    "comparar_grades", "gerar_grade_ortools", "diagnosticar_grade", "auditar_solucao",
    "consolidar_distribuicao", "resumir_distribuicao", "substituir_docente_vinculos",
    "texto_celula", "booleano_celula", "ler_intervalo", "margem_minutos",
    "compromissos_cadastrados", "fixacoes_da_protecao", "conferir_protecao", "turno_intervalo",
    "atividade_evento", "eventos_regulares", "eventos_compartilhados_integracao",
    "conflito_eventos", "conflitos_integrados", "gerar_acompanhamentos", "quadro_vinculos_docentes", "comparar_regular_acompanhamento", "custo_proximidade_acompanhamento",
    "hash_estado_previa", "quadro_previa", "restaurar_quadro_previa", "previa_compativel",
    "validar_disponibilidade_substituicoes", "candidatos_substituicao", "resumo_substituicoes_docentes", "substituicao_hora_aula_valida", "montar_tempos_aula", "redimensionar_tempos_aula", "segmento_remuneracao", "resumo_substituicoes_segmentos", "data_calendario", "validar_periodo_calendario", "validar_eventos_calendario", "calendario_da_unidade", "resumo_dias_calendario",
}
CONSTANTS = {"DIAS_SEMANA", "SLOTS_DEFINICAO", "SCHEMAS"}

class State(dict):
    __getattr__ = dict.__getitem__
    __setattr__ = dict.__setitem__

def load_engine():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    compile(source, "app.py", "exec")  # validates the entire application's syntax
    tree = ast.parse(source)
    body = [
        n for n in tree.body
        if (isinstance(n, ast.FunctionDef) and n.name in NAMES)
        or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in CONSTANTS for t in n.targets))
    ]
    st = types.SimpleNamespace(session_state=State())
    ns = {"pd":pd, "datetime":datetime, "cp_model":cp_model, "st":st, "re":re, "json":json, "hashlib":hashlib}
    exec(compile(ast.Module(body=body,type_ignores=[]),"app_engine","exec"),ns)
    assert NAMES <= ns.keys()
    return ns,st.session_state

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.f,self.s=load_engine()
        for k,cols in self.f["SCHEMAS"].items():
            self.s[k]=pd.DataFrame(columns=cols)
        self.s.horarios_segmentos={"Fund II Manhã":self.f["SLOTS_DEFINICAO"]["Fund II Manhã"][:2]}
        self.s.periodo_letivo={"inicio":"","fim":""}
        self.s.regras={"intervalo_min":90,"coordenacao_min":50,"bloquear_extensao":True,"peso_janelas":1}
        self.s.turmas_df=pd.DataFrame([
            {"Turma":t,"Serie":"6º","Segmento":"Fund II Manhã","Turno":"Manhã","Sala":s,"Dias_6_Aula":""}
            for t,s in [("T1","S1"),("T2","S2")]
        ])
        self.s.professores_df=pd.DataFrame([
            {"Professor":p,"Bloqueio_Manha":False,"Bloqueio_Tarde":True,"Max_Aulas_Dia":2,"Observacoes":""}
            for p in ["P1","P2","P3","P4"]
        ])
        self.s.matriz_df=pd.DataFrame([
            {"Turma":t,"Disciplina":d,"Professor":p,"Aulas_Semana":q}
            for t,d,p,q in [("T1","EDF","P1 / P2",2),("T2","EDF","P1 / P2",2),("T1","MAT","P3",8),("T2","POR","P4",8)]
        ])
        self.s.grupos_compartilhados_df=pd.DataFrame([{"Grupo":"G1","Turmas":"T1 | T2","Disciplina":"EDF","Professor":"P1 / P2","Aulas_Semana":2,"Horarios_Referencia":"","Fixar_Referencia":False}])
        self.s.aulas_fixadas_df=pd.DataFrame([{"Turma":"T1","Disciplina":"EDF","Professor":"P1 / P2","Dia":"Terça","Horario":"07:20 - 08:10"}])
        self.s.disponibilidade_df=pd.DataFrame([{"Professor":"P2","Dia":"Segunda","Inicio":"07:20","Fim":"08:10"}])

    def solve(self,ref=None):
        grade,msg=self.f["gerar_grade_ortools"](ref)
        self.assertIsNotNone(grade,msg)
        return grade,self.s["_coord_resultado_temporario"].copy()

    def test_automatic_exit_distribution_27_lessons_afternoon(self):
        seg="Fund II Tarde"
        self.s.horarios_segmentos={seg:self.f["SLOTS_DEFINICAO"][seg]}
        self.s.regras.update(coordenacao_min=0,distribuicao_diaria={seg:{
            d:{"minimo":5,"maximo":5 if d in ("Segunda","Sexta") else 6}
            for d in self.f["DIAS_SEMANA"]}})
        self.s.turmas_df=pd.DataFrame([{"Turma":"T1","Serie":"6º","Segmento":seg,"Turno":"Tarde","Sala":"S1","Dias_6_Aula":""}])
        self.s.professores_df.loc[:,"Bloqueio_Tarde"]=False
        self.s.professores_df.loc[:,"Max_Aulas_Dia"]=6
        self.s.matriz_df=pd.DataFrame([{"Turma":"T1","Disciplina":d,"Professor":p,"Aulas_Semana":9} for d,p in [("MAT","P1"),("POR","P2"),("CIE","P3")]])
        for k in ("grupos_compartilhados_df","aulas_fixadas_df","disponibilidade_df"):
            self.s[k]=pd.DataFrame(columns=self.f["SCHEMAS"][k])
        grade,coord=self.solve()
        self.assertEqual(len(grade),27)
        cont=grade.groupby("Dia").size()
        self.assertEqual(cont["Segunda"],5)
        self.assertEqual(cont["Sexta"],5)
        self.assertEqual(sum(cont==6),2)
        for dia,g in grade.groupby("Dia"):
            self.assertEqual(set(g["Aula"]),{f"{n}ª Aula" for n in range(1,len(g)+1)})
        self.assertTrue(grade[grade.Aula=="6ª Aula"].Horario.eq("17:50 - 18:40").all())
        self.s.grade_protegida_df=grade.copy()
        nova,_=self.solve()
        self.assertTrue(self.f["conferir_protecao"](nova,grade))
        self.s.matriz_df.loc[0,"Aulas_Semana"]=11
        invalid,msg=self.f["gerar_grade_ortools"]()
        self.assertIsNone(invalid)
        self.assertIn("Matriz incompleta",msg)

    def test_automatic_exit_distribution_morning_all_weekdays(self):
        seg="Fund II Manhã"
        self.s.horarios_segmentos={seg:self.f["SLOTS_DEFINICAO"][seg]}
        self.s.regras.update(coordenacao_min=0,distribuicao_diaria={seg:{
            d:{"minimo":5,"maximo":6} for d in self.f["DIAS_SEMANA"]}})
        self.s.turmas_df=pd.DataFrame([{"Turma":"T1","Serie":"6º","Segmento":seg,"Turno":"Manhã","Sala":"S1","Dias_6_Aula":""}])
        self.s.professores_df.loc[:,"Max_Aulas_Dia"]=6
        self.s.matriz_df=pd.DataFrame([{"Turma":"T1","Disciplina":d,"Professor":p,"Aulas_Semana":9} for d,p in [("MAT","P1"),("POR","P2"),("CIE","P3")]])
        for k in ("grupos_compartilhados_df","aulas_fixadas_df","disponibilidade_df"):
            self.s[k]=pd.DataFrame(columns=self.f["SCHEMAS"][k])
        self.s.aulas_fixadas_df=pd.DataFrame([{"Turma":"T1","Disciplina":"MAT","Professor":"P1","Dia":"Segunda","Horario":"11:50 - 12:40"}])
        grade,_=self.solve()
        self.assertEqual(len(grade),27)
        cont=grade.groupby("Dia").size()
        self.assertEqual(cont["Segunda"],6)
        self.assertEqual(sum(cont==6),2)
        self.assertEqual(self.s.turmas_df.iloc[0]["Dias_6_Aula"],"")

    def test_integrated_group_lock_coordination(self):
        grade,coord=self.solve()
        self.assertEqual(len(grade),20)
        self.assertEqual(grade.groupby("Turma").size().to_dict(),{"T1":10,"T2":10})
        self.assertFalse(grade.duplicated(["Turma","Dia","Horario"]).any())
        edf=grade[grade.Disciplina=="EDF"]
        self.assertEqual(len(edf),4)
        self.assertEqual(edf.groupby(["Dia","Horario"]).size().tolist(),[2,2])
        self.assertEqual(len(edf[(edf.Dia=="Terça")&(edf.Horario=="07:20 - 08:10")]),2)
        self.assertTrue(edf[(edf.Dia=="Segunda")&(edf.Horario=="07:20 - 08:10")].empty)
        self.assertEqual(set(coord.Professor),{"P1","P2","P3","P4"})
        self.assertEqual(len(coord),4)
        tm=self.f["time_to_min"]
        for c in coord.to_dict("records"):
            self.assertEqual(tm(c["Fim"])-tm(c["Inicio"]),50)
            for r in grade.to_dict("records"):
                if r["Dia"]==c["Dia"] and c["Professor"] in self.f["nomes_docentes"](r["Professor"]):
                    a,b=map(tm,r["Horario"].split(" - "))
                    self.assertFalse(self.f["intervals_overlap"](a,b,tm(c["Inicio"]),tm(c["Fim"])))
            if c["Professor"]=="P2" and c["Dia"]=="Segunda":
                self.assertFalse(self.f["intervals_overlap"](tm(c["Inicio"]),tm(c["Fim"]),440,490))
        diag=self.f["diagnosticar_grade"](grade)
        self.assertFalse((diag["Situação"]=="Conferir sobreposição").any())

    def test_substitute_declared_availability_and_conflicts(self):
        grade,coord=self.solve()
        aula=grade[(grade.Turma=="T1")&(grade.Dia=="Segunda")&(grade.Disciplina=="MAT")].iloc[0].to_dict()
        data=pd.Timestamp("2027-02-01")
        self.s.professores_df=pd.concat([self.s.professores_df,pd.DataFrame([
            {"Professor":"P5","Bloqueio_Manha":False,"Bloqueio_Tarde":False,"Max_Aulas_Dia":5,"Observacoes":""},
            {"Professor":"P6","Bloqueio_Manha":False,"Bloqueio_Tarde":False,"Max_Aulas_Dia":5,"Observacoes":""}
        ])],ignore_index=True)
        disponiveis=pd.DataFrame([{"Professor":"P5","Dia":"Segunda","Inicio":"07:00","Fim":"12:00","Valido_De":"2027-02-01","Valido_Ate":"2027-02-28","Observacao":""}])
        eventos=self.f["eventos_regulares"](grade)
        registros=self.s.substituicoes_df
        def candidatos():
            return self.f["candidatos_substituicao"](data,aula,grade,self.s.professores_df,self.s.matriz_df,disponiveis,registros,eventos,self.s.disponibilidade_df,90)
        self.assertEqual(candidatos().Professor.tolist(),["P5"])
        self.assertEqual(candidatos().iloc[0]["Experiência na matriz"],"Outra disciplina")
        # Sem disponibilidade expressa, P6 jamais é oferecido.
        disponiveis.loc[0,"Valido_Ate"]="2027-02-01"
        self.assertEqual(candidatos().Professor.tolist(),["P5"])
        a,b=self.f["ler_intervalo"](*aula["Horario"].split(" - "))
        evento=dict(eventos[0],professores={"P5"},dia=aula["Dia"],a=a,b=b,turno=aula["Turno"],tipo="Coordenação",sala=None)
        eventos.append(evento)
        self.assertTrue(candidatos().empty)
        eventos.pop()
        registros=pd.DataFrame([{"Data":"2027-02-01","Turma":"T2","Horario":aula["Horario"],"Turno":"Manhã","Status":"Confirmada","Substituto":"P5","Titular":"P4"}])
        self.assertTrue(candidatos().empty)
        registros.loc[0,"Status"]="Cancelada"
        self.assertEqual(candidatos().Professor.tolist(),["P5"])
        registros.loc[0,["Turma","Status"]]=["T1","Confirmada"]
        with self.assertRaisesRegex(ValueError,"Já existe"):
            candidatos()
        registros=registros.iloc[0:0]
        disponiveis.loc[0,"Valido_De"]="2027-02-02"
        disponiveis.loc[0,"Valido_Ate"]="2027-02-28"
        self.assertTrue(candidatos().empty)
        disponiveis.loc[0,"Valido_De"]="2027-02-01"
        self.s.disponibilidade_df=pd.DataFrame([{"Professor":"P5","Dia":"Segunda","Inicio":"07:00","Fim":"12:00"}])
        self.assertTrue(candidatos().empty)

    def test_calendars_are_independent_and_weekdays_counted_once(self):
        validar=self.f["validar_eventos_calendario"]
        sede={"id":"sede","situacao":"operacional"}
        nucleo={"id":"nucleo","situacao":"planejada"}
        social={"id":"social","situacao":"planejada"}
        periodo=self.f["validar_periodo_calendario"]("01/02/2027","05/02/2027")
        eventos=validar(pd.DataFrame([
            {"Data":"01/02/2027","Evento":"Feriado","Suspender_Aulas":"Sim"},
            {"Data":"2027-02-01","Evento":"Recesso","Suspender_Aulas":"Sim"},
            {"Data":"02/02/2027","Evento":"Reunião","Suspender_Aulas":"Não"},
        ]))
        outro=validar(pd.DataFrame([{"Data":"2027-02-03","Evento":"Recesso","Suspender_Aulas":"Sim"}]))
        mapa={"nucleo":{"periodo":periodo,"eventos":outro.to_dict("records")}}
        cal=self.f["calendario_da_unidade"]
        resumo=self.f["resumo_dias_calendario"]
        p,e=cal(sede,periodo,eventos,mapa)
        self.assertEqual(resumo(p,e)["Dias disponíveis"].sum(),4)
        self.assertEqual(resumo(p,e).iloc[0]["Suspensões"],1)
        p,e=cal(nucleo,periodo,eventos,mapa)
        self.assertEqual(resumo(p,e).iloc[2]["Suspensões"],1)
        self.assertEqual(resumo(p,e).iloc[0]["Suspensões"],0)
        p,e=cal(social,periodo,eventos,mapa)
        self.assertTrue(e.empty)
        self.assertTrue(resumo(p,e).empty)
        with self.assertRaises(ValueError):
            self.f["validar_periodo_calendario"]("2027-02-05","2027-02-01")
        with self.assertRaises(ValueError):
            validar(pd.DataFrame([{"Data":"31/02/2027","Evento":"Inválido","Suspender_Aulas":"Sim"}]))
        with self.assertRaises(ValueError):
            validar(pd.DataFrame([{"Data":"2027-02-01","Evento":"Evento","Suspender_Aulas":""}]))

    def test_configurable_school_lesson_duration_and_count(self):
        montar=self.f["montar_tempos_aula"]
        tempos=montar("07:00",60,4,{2:20})
        self.assertEqual(len(tempos),4)
        self.assertEqual(tempos[2]["inicio"],"09:20")
        self.assertEqual(tempos[-1]["fim"],"11:20")
        novo=self.f["redimensionar_tempos_aula"](tempos,45)
        self.assertEqual(novo[2]["inicio"],"08:50")
        self.assertEqual(novo[-1]["fim"],"10:20")
        with self.assertRaises(ValueError):
            montar("23:30",60,2)
        with self.assertRaises(ValueError):
            montar("07:00",0,4)
        with self.assertRaises(ValueError):
            montar("07:00",60,4,{4:20})

    def test_substitution_preserves_original_duration(self):
        f=self.f["substituicao_hora_aula_valida"]
        self.assertTrue(f({"Minutos":50}))
        self.assertTrue(f({"Minutos":60,"Minutos_Hora_Aula":60}))
        self.assertTrue(f({"Minutos":45,"Minutos_Hora_Aula":45}))
        self.assertFalse(f({"Minutos":40,"Minutos_Hora_Aula":60}))
        self.assertFalse(f({"Minutos":60}))
        reg=pd.DataFrame([{"Titular":"P1","Substituto":"P2","Status":"Realizada","Minutos":60,"Minutos_Hora_Aula":60,"Segmento":"Fund I Manhã"}])
        r=self.f["resumo_substituicoes_docentes"](pd.DataFrame({"Professor":["P1","P2"]}),reg).set_index("Professor")
        self.assertEqual(r.loc["P2","Fund. I (h/a)"],1)
        self.assertEqual(r.loc["P2","Total h/a"],1)

    def test_segment_of_covered_class_and_fifty_minute_units(self):
        profs=pd.DataFrame({"Professor":["P1","P2","P3"]})
        reg=pd.DataFrame([
            {"Titular":"P1","Substituto":"P2","Status":"Realizada","Minutos":50,"Segmento":"Médio Manhã"},
            {"Titular":"P1","Substituto":"P2","Status":"Realizada","Minutos":50,"Segmento":"Fund II Tarde"},
            {"Titular":"P1","Substituto":"P2","Status":"Realizada","Minutos":50,"Segmento":"Fund II Manhã"},
            {"Titular":"P1","Substituto":"P2","Status":"Confirmada","Minutos":50,"Segmento":"Médio Manhã"},
            {"Titular":"P1","Substituto":"P2","Status":"Cancelada","Minutos":50,"Segmento":"Fund II Tarde"},
            {"Titular":"P1","Substituto":"P2","Status":"Realizada","Minutos":40,"Segmento":"Médio Manhã"},
            {"Titular":"P1","Substituto":"P2","Status":"Realizada","Minutos":50,"Segmento":"Desconhecido"}
        ])
        r=self.f["resumo_substituicoes_docentes"](profs,reg).set_index("Professor")
        self.assertEqual(r.loc["P2","Fund. II (h/a)"],2)
        self.assertEqual(r.loc["P2","Médio (h/a)"],1)
        self.assertEqual(r.loc["P2","Total h/a"],3)
        self.assertEqual(r.loc["P2","Conferir antes da folha"],2)
        self.assertEqual(r.loc["P2","Minutos realizados"],240)
        self.assertEqual(r.loc["P3","Total h/a"],0)
        detalhe=self.f["resumo_substituicoes_segmentos"](profs,reg)
        seg=detalhe[detalhe.Professor=="P2"].set_index("Segmento")
        self.assertEqual(seg.loc["Ensino Fundamental II","Horas-aula"],2)
        self.assertEqual(seg.loc["Ensino Médio","Conferir antes da folha"],1)
        self.assertEqual(seg.loc["Segmento a conferir","Conferir antes da folha"],1)
        self.assertEqual(self.f["segmento_remuneracao"]("Fund I Manhã"),"Ensino Fundamental I")
        self.assertEqual(self.f["segmento_remuneracao"]("Ensino Fundamental"),"Fundamental — etapa a conferir")

    def test_report_includes_all_teachers_and_distinguishes_status(self):
        profs=pd.DataFrame({"Professor":["P1","P2","P3","P4"]})
        reg=pd.DataFrame([
            {"Titular":"P1","Substituto":"P2","Status":"Realizada","Minutos":50},
            {"Titular":"P1","Substituto":"P2","Status":"Confirmada","Minutos":50},
            {"Titular":"P3","Substituto":"P2","Status":"Cancelada","Minutos":50},
            {"Titular":"P1","Substituto":"Professor antigo","Status":"Realizada","Minutos":100}
        ])
        r=self.f["resumo_substituicoes_docentes"](profs,reg).set_index("Professor")
        self.assertEqual(set(r.index),{"P1","P2","P3","P4","Professor antigo"})
        self.assertEqual(r.loc["P2","Realizadas"],1)
        self.assertEqual(r.loc["P2","Confirmadas"],1)
        self.assertEqual(r.loc["P2","Canceladas"],1)
        self.assertEqual(r.loc["P2","Minutos realizados"],50)
        self.assertEqual(r.loc["P1","Aulas próprias com cobertura ativa"],3)
        self.assertEqual(r.loc["P4","Realizadas"],0)
        self.assertEqual(r.loc["P4","Horas realizadas"],"0h00")
        vazio=self.f["resumo_substituicoes_docentes"](profs,reg.iloc[0:0])
        self.assertEqual(len(vazio),4)
        self.assertEqual(vazio["Realizadas"].sum(),0)

    def test_substitute_shared_class_rejected(self):
        grade,_=self.solve()
        aula=grade[(grade.Dia=="Terça")&(grade.Disciplina=="EDF")].iloc[0].to_dict()
        with self.assertRaisesRegex(ValueError,"compartilhadas"):
            self.f["candidatos_substituicao"]("2027-02-02",aula,grade,self.s.professores_df,self.s.matriz_df,self.s.disponibilidade_substituicoes_df,self.s.substituicoes_df,self.f["eventos_regulares"](grade),self.s.disponibilidade_df,90)

    def test_inconsistent_lock_rejected(self):
        self.s.aulas_fixadas_df.loc[0,"Dia"]="Segunda"
        grade,msg=self.f["gerar_grade_ortools"]()
        self.assertIsNone(grade)
        self.assertIn("fixada",msg)

    def test_recalculation_preserves_feasible_reference(self):
        grade,_=self.solve()
        nova,_=self.solve(grade)
        diff,iguais=self.f["comparar_grades"](grade,nova)
        self.assertEqual(iguais,20)
        self.assertTrue(diff.empty)

    def test_missing_group_rejected(self):
        self.s.grupos_compartilhados_df=self.s.grupos_compartilhados_df.iloc[0:0]
        grade,msg=self.f["gerar_grade_ortools"]()
        self.assertIsNone(grade)
        self.assertIn("compartilhadas",msg)

    def test_distribution_summary_matches_matrix(self):
        det=self.f["consolidar_distribuicao"](self.s.matriz_df,self.s.turmas_df)
        resumo=self.f["resumir_distribuicao"](det)
        self.assertEqual(len(det),4)
        self.assertEqual(int(resumo["Turma-tempos"].sum()),20)
        self.assertEqual(int(resumo.loc[resumo.Disciplina=="EDF","Turma-tempos"].iloc[0]),4)

    def test_group_substitution_preserves_load_and_locks(self):
        m,g,f,diff=self.f["substituir_docente_vinculos"](self.s.matriz_df,self.s.grupos_compartilhados_df,self.s.aulas_fixadas_df,self.s.turmas_df,self.s.professores_df,[0],"P1","P3",90)
        self.assertEqual(len(diff),2)
        self.assertEqual(m.Aulas_Semana.tolist(),self.s.matriz_df.Aulas_Semana.tolist())
        self.assertEqual(set(m.loc[m.Disciplina=="EDF","Professor"]),{"P3 / P2"})
        self.assertEqual(g.iloc[0].Professor,"P3 / P2")
        self.assertEqual(f.iloc[0].Professor,"P3 / P2")
        self.assertEqual(self.s.matriz_df.iloc[0].Professor,"P1 / P2")

    def test_reject_substitution_by_group_partner(self):
        with self.assertRaises(ValueError):
            self.f["substituir_docente_vinculos"](self.s.matriz_df,self.s.grupos_compartilhados_df,self.s.aulas_fixadas_df,self.s.turmas_df,self.s.professores_df,[0],"P1","P2",90)

    def test_protected_class_exact_preservation(self):
        grade,_=self.solve()
        self.s.grade_protegida_df=grade[grade.Turma=="T1"].copy()
        nova,_=self.solve()
        self.assertTrue(self.f["conferir_protecao"](nova,self.s.grade_protegida_df))
        self.assertEqual(len(nova[nova.Turma=="T1"]),10)

    def test_external_commitment_blocks_locked_lesson(self):
        self.s.compromissos_externos_df=pd.DataFrame([{"Unidade":"Outra","Professor":"P2","Dia":"Terça","Inicio":"07:20","Fim":"08:10","Margem_Antes_Min":0,"Margem_Depois_Min":0,"Atividade":"Aula"}])
        grade,msg=self.f["gerar_grade_ortools"]()
        self.assertIsNone(grade)
        self.assertIn("fixada",msg)

    def test_draft_complement_does_not_block_regular(self):
        self.s.escolinhas_df=pd.DataFrame([{"Codigo":"ESC1","Modalidade":"Teatro","Unidade":"Outra","Professor":"P2","Dia":"Terça","Inicio":"07:20","Fim":"08:10","Duracao":"50 min","Publico":"6º"}])
        grade,_=self.solve()
        self.assertEqual(len(grade),20)
        self.s.escolinhas_publicadas_df=self.s.escolinhas_df.copy()
        grade,msg=self.f["gerar_grade_ortools"]()
        self.assertIsNone(grade)
        self.assertIn("fixada",msg)

    def test_shared_teacher_report_preserves_identity_and_inactive_links(self):
        docentes=[{"id":"d1","nome":"Docente renomeado","codigo_interno":"1","ativo":True},
                  {"id":"d2","nome":"Docente renomeado","codigo_interno":"2","ativo":False}]
        unidades=[{"id":"u1","nome":"Sede"},{"id":"u2","nome":"Núcleo"}]
        vinculos=[{"docente_id":"d1","unidade_id":"u1","ativo":True,"nome_legado":"Nome anterior","turno":"Manhã"},
                  {"docente_id":"d1","unidade_id":"u2","ativo":True,"turno":"Tarde"},
                  {"docente_id":"d2","unidade_id":"u2","ativo":True,"turno":"Manhã"}]
        r=self.f["quadro_vinculos_docentes"](docentes,vinculos,unidades)
        self.assertEqual(len(r),3)
        self.assertEqual(set(r[r["Código interno"]=="1"].Unidade),{"Sede","Núcleo"})
        self.assertEqual(r[r.Unidade=="Sede"].iloc[0]["Nome na grade anterior"],"Nome anterior")
        self.assertFalse(r[r["Código interno"]=="2"].iloc[0]["Vínculo ativo"])
        self.assertTrue(self.f["quadro_vinculos_docentes"]([],[],[]).empty)

    def test_compare_accompaniment_to_regular_schedule(self):
        grade=pd.DataFrame([
            {"Turma":"T1","Professor":"P1 / P2","Disciplina":"MAT","Dia":"Terça","Horario":"07:20 - 08:10","Turno":"Manhã","Sala":"S1"},
            {"Turma":"T2","Professor":"P1","Disciplina":"MAT","Dia":"Terça","Horario":"08:10 - 09:00","Turno":"Manhã","Sala":"S2"},
        ])
        ap=pd.DataFrame([
            {"Professor":"P3","Professor_Origem":"P1","Disciplina":"MAT","Series_Atendidas":"6º","Turno_Origem":"Manhã","Dia":"Terça","Inicio":"13:20","Fim":"14:10","Sala":"AP1"},
            {"Professor":"P2","Disciplina":"MAT","Series_Atendidas":"6º","Turno_Origem":"Tarde","Dia":"Terça","Inicio":"07:20","Fim":"08:10","Sala":"S1"},
            {"Professor":"P4","Disciplina":"POR","Series_Atendidas":"6º","Turno_Origem":"Manhã","Dia":"Quarta","Inicio":"13:20","Fim":"14:10","Sala":"AP1"},
        ])
        comp=self.f["comparar_regular_acompanhamento"](grade,ap,self.s.turmas_df,historico=True)
        self.assertEqual(comp.iloc[0]["Professor comparado"],"P1")
        self.assertEqual(comp.iloc[0]["Aulas no mesmo dia"],2)
        self.assertEqual(comp.iloc[0]["Menor distância regular (min)"],260)
        self.assertEqual(comp.iloc[0]["Séries com vínculo na disciplina"],"6º")
        self.assertTrue(comp.iloc[1]["Choque docente"])
        self.assertTrue(comp.iloc[1]["Choque sala"])
        self.assertFalse(comp.iloc[2]["Docente na grade"])
        atual=self.f["comparar_regular_acompanhamento"](grade,ap,self.s.turmas_df)
        self.assertFalse(atual.iloc[0]["Docente na grade"])
        evento={"dia":"Terça","professores":{"P1"},"a":540,"b":590}
        regular=[{"dia":"Terça","professores":{"P1"},"a":490,"b":540}]
        custo=self.f["custo_proximidade_acompanhamento"]
        self.assertEqual(custo(evento,regular),0)
        self.assertEqual(custo(dict(evento,dia="Quarta"),regular),16)

    def test_accompaniment_independent_and_same_audience(self):
        grade,coord=self.solve()
        self.s.horarios_segmentos["Fund II Tarde"]=self.f["SLOTS_DEFINICAO"]["Fund II Tarde"][:2]
        self.s.professores_df.loc[self.s.professores_df.Professor.isin(["P1","P4"]),"Bloqueio_Tarde"]=False
        ap=pd.DataFrame([{"Publico":"6º Manhã","Series_Atendidas":"6º","Disciplina":d,"Professor":p,"Dia":"Terça","Inicio":"13:20","Fim":"14:10","Turno_Origem":"Manhã","Sala":"AP1","Fixar":False} for d,p in [("MAT","P1"),("POR","P4")]])
        original=grade.copy(deep=True)
        proposta,msg=self.f["gerar_acompanhamentos"](ap,grade,coord,self.s.escolinhas_publicadas_df,self.s.compromissos_externos_df,self.s.professores_df.set_index("Professor"),self.s.turmas_df,self.s.disponibilidade_df,["AP1","AP2"],90)
        self.assertIsNotNone(proposta,msg)
        self.assertEqual(len(proposta),2)
        self.assertFalse(proposta.duplicated(["Dia","Inicio"]).any())
        self.assertTrue((proposta.Inicio>="13:20").all())
        pd.testing.assert_frame_equal(grade,original)
        conflitos=self.f["conflitos_integrados"](grade,coord,proposta,self.s.escolinhas_publicadas_df,self.s.compromissos_externos_df,self.s.professores_df.set_index("Professor"),self.s.turmas_df,self.s.disponibilidade_df,90)
        self.assertTrue(conflitos.empty,conflitos.to_string())

    def test_draft_hash_canonical_and_revision(self):
        h=self.f["hash_estado_previa"]
        a='{"matriz":[{"q":2,"nota":NaN}],"regras":{"peso":1}}'
        b='{"regras":{"peso":1.0},"matriz":[{"nota":null,"q":2.0}]}'
        self.assertEqual(h(a),h(b))
        previa={"hash_base":h(a),"rev":10}
        self.assertTrue(self.f["previa_compativel"](previa,b,10))
        self.assertFalse(self.f["previa_compativel"](previa,b,11))
        self.assertFalse(self.f["previa_compativel"](previa,b.replace('2.0','3.0'),10))

    def test_draft_roundtrip_preserves_grade_and_empty_columns(self):
        grade,coord=self.solve()
        for df in (grade,coord,pd.DataFrame(columns=["Turma","Dia"])):
            quadro=self.f["quadro_previa"](df)
            reloaded=self.f["restaurar_quadro_previa"](json.loads(json.dumps(quadro,sort_keys=True)))
            pd.testing.assert_frame_equal(df.reset_index(drop=True),reloaded,check_dtype=False)

    def test_incomplete_matrix_rejected(self):
        self.s.matriz_df.loc[2,"Aulas_Semana"]=7
        grade,msg=self.f["gerar_grade_ortools"]()
        self.assertIsNone(grade)
        self.assertIn("Matriz incompleta",msg)

if __name__=="__main__":
    unittest.main(verbosity=2)
