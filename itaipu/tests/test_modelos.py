from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from itaipu.models import Destino, EntidadeLocal
from obras.models import Municipio


class EntidadeLocalTest(TestCase):
    def test_entidade_local_registra_quem_incluiu(self):
        foz = Municipio.objects.create(cod_ibge=4108304, nome="Foz do Iguaçu", nome_normalizado="foz do iguacu", lat=-25.5, lon=-54.6)
        User.objects.create_superuser("admin", "a@exemplo.gov.br", "senha-forte-123")
        self.client.login(username="admin", password="senha-forte-123")
        r = self.client.post(reverse("admin:itaipu_entidadelocal_add"), {
            "nome_exibicao": "FPTI-BR", "destino": Destino.MUNICIPIO_PR, "municipio": foz.pk, "observacao": "Sede em Foz",
        })
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["adminform"].form.errors)
        e = EntidadeLocal.objects.get()
        self.assertEqual(e.incluido_por, "admin")
        self.assertEqual(e.nome_normalizado, "fpti br")


class SemearEntidadesTest(TestCase):
    def test_semear_e_idempotente(self):
        from django.core.management import call_command

        Municipio.objects.create(cod_ibge=4108304, nome="Foz do Iguaçu", nome_normalizado="foz do iguacu", lat=-25.5, lon=-54.6)
        call_command("semear_entidades_itaipu", stdout=open("/dev/null", "w"))
        n = EntidadeLocal.objects.count()
        call_command("semear_entidades_itaipu", stdout=open("/dev/null", "w"))
        self.assertEqual(EntidadeLocal.objects.count(), n)
        self.assertTrue(EntidadeLocal.objects.filter(nome_normalizado="fpti", incluido_por__startswith="carga inicial").exists())


class NomeRepetidoTest(TestCase):
    def test_nome_que_normaliza_igual_e_recusado_no_formulario(self):
        from django.core.exceptions import ValidationError

        EntidadeLocal.objects.create(nome_exibicao="FPTI-BR", destino=Destino.FORA_PR)
        with self.assertRaises(ValidationError):
            EntidadeLocal(nome_exibicao="FPTI BR", destino=Destino.FORA_PR).full_clean()
        e = EntidadeLocal.objects.get()
        e.full_clean()  # editar a mesma entidade continua valendo
