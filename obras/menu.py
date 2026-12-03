from django.urls import reverse


def build(request):
    """Menu lateral. `atual` marca o item da página aberta (aria-current)."""
    itens = [
        ("Obras federais no PR", [("Mapa", "obras:mapa", "map-pin"), ("Lista de obras", "obras:lista", "file-text")]),
        ("Tribunais de contas", [("Mapa de apontamentos", "apontamentos:mapa", "scale"), ("Lista de apontamentos", "apontamentos:lista", "list")]),
        ("Itaipu Binacional", [("Painel", "itaipu:painel", "landmark"), ("Mapa", "itaipu:mapa", "map-pin"), ("Lista", "itaipu:lista", "list")]),
        ("Transparência", [("Sobre os dados", "obras:sobre", "info")]),
    ]
    nome_atual = getattr(getattr(request, "resolver_match", None), "view_name", None)
    return [
        {"grupo": grupo, "itens": [{"rotulo": r, "url": reverse(n), "icone": i, "atual": n == nome_atual} for r, n, i in lista]}
        for grupo, lista in itens
    ]
