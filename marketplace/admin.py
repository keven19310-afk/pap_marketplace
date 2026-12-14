from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.db.models import Sum
from django.utils.html import format_html
from decimal import Decimal
from .models import Produto, PropostaTroca, PedidoProcura, MensagemContacto, Encomenda

User = get_user_model()

# 1. Gestão de Utilizadores
@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'email', 'saldo_disponivel', 'saldo_cativo', 'is_staff')
    fieldsets = UserAdmin.fieldsets + (
        ('Carteira Segunda Vida', {'fields': ('saldo_disponivel', 'saldo_cativo')}),
    )

# 2. Gestão de Produtos + Dashboard de Inventário
@admin.register(Produto)
class ProdutoAdmin(admin.ModelAdmin):
    list_display = ('titulo', 'vendedor', 'preco_formatado', 'quantidade', 'categoria', 'badge_status', 'aceita_troca', 'taxa_troca_paga', 'data_criacao')
    list_filter = ('status', 'categoria', 'aceita_troca')
    search_fields = ('titulo', 'descricao', 'localizacao')
    change_list_template = 'admin/marketplace/produto/change_list.html'

    def preco_formatado(self, obj):
        return format_html('<strong style="color: #0f172a;">{} €</strong>', obj.preco)
    preco_formatado.short_description = 'Preço'
    preco_formatado.admin_order_field = 'preco'

    def badge_status(self, obj):
        cores = {
            'disponivel': ('#dcfce7', '#166534', 'Disponível'),
            'vendido': ('#fee2e2', '#991b1b', 'Vendido'),
            'trocado': ('#e0f2fe', '#075985', 'Trocado'),
        }
        bg, text, label = cores.get(obj.status, ('#f1f5f9', '#334155', obj.get_status_display()))
        return format_html(
            '<span style="background: {}; color: {}; padding: 4px 10px; border-radius: 999px; font-size: 11px; font-weight: 700;">{}</span>',
            bg, text, label
        )
    badge_status.short_description = 'Estado'
    badge_status.admin_order_field = 'status'

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}

        total_produtos = Produto.objects.count()
        disponiveis = Produto.objects.filter(status='disponivel')
        vendidos = Produto.objects.filter(status='vendido').count()
        trocados = Produto.objects.filter(status='trocado').count()
        aceitam_troca = disponiveis.filter(aceita_troca=True).count()

        valor_stock = sum((p.preco * p.quantidade) for p in disponiveis) or Decimal('0.00')
        unidades_stock = disponiveis.aggregate(total=Sum('quantidade'))['total'] or 0

        extra_context['resumo_produtos'] = {
            'total_produtos': total_produtos,
            'disponiveis': disponiveis.count(),
            'unidades_stock': unidades_stock,
            'vendidos_trocados': vendidos + trocados,
            'aceitam_troca': aceitam_troca,
            'valor_stock': valor_stock,
        }

        return super().changelist_view(request, extra_context=extra_context)

# 3. Gestão de Encomendas + Painel Financeiro da Plataforma (Comissões 5% + Taxas de Troca 5 €)
@admin.register(Encomenda)
class EncomendaAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'produto', 'comprador', 'vendedor', 'quantidade',
        'valor_total', 'comissao_plataforma', 'valor_liquido_vendedor',
        'metodo_pagamento', 'status', 'data_compra'
    )
    list_filter = ('status', 'metodo_pagamento', 'data_compra')
    search_fields = ('produto__titulo', 'comprador__username', 'vendedor__username')
    readonly_fields = ('data_compra',)
    change_list_template = 'admin/marketplace/encomenda/change_list.html'

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}

        encomendas_validas = Encomenda.objects.exclude(status='cancelada')
        totais = encomendas_validas.aggregate(
            volume_total=Sum('valor_total'),
            receita_comissoes=Sum('comissao_plataforma'),
            liquido_vendedores=Sum('valor_liquido_vendedor'),
        )

        receita_concluida = Encomenda.objects.filter(status='concluida').aggregate(
            total=Sum('comissao_plataforma')
        )['total'] or Decimal('0.00')

        receita_retida = Encomenda.objects.filter(status__in=['paga_retida', 'enviada']).aggregate(
            total=Sum('comissao_plataforma')
        )['total'] or Decimal('0.00')

        # Soma das taxas de ativação de troca (5,00 € por anúncio com troca ativa)
        receita_trocas = Produto.objects.aggregate(
            total=Sum('taxa_troca_paga')
        )['total'] or Decimal('0.00')

        receita_vendas = totais['receita_comissoes'] or Decimal('0.00')

        carteiras = User.objects.aggregate(
            total_cativo=Sum('saldo_cativo'),
            total_disponivel=Sum('saldo_disponivel'),
        )

        extra_context['resumo_financeiro'] = {
            'volume_total': totais['volume_total'] or Decimal('0.00'),
            'receita_comissoes': receita_vendas + receita_trocas,
            'receita_concluida': receita_concluida + receita_trocas,
            'receita_retida': receita_retida,
            'total_cativo': carteiras['total_cativo'] or Decimal('0.00'),
            'total_disponivel': carteiras['total_disponivel'] or Decimal('0.00'),
        }

        return super().changelist_view(request, extra_context=extra_context)

# 4. Propostas de Troca, Pedidos de Procura e Mensagens de Suporte
@admin.register(PropostaTroca)
class PropostaTrocaAdmin(admin.ModelAdmin):
    list_display = ('produto_alvo', 'produto_oferecido', 'proponente', 'proprietario', 'valor_ajuste', 'status', 'data_proposta')
    list_filter = ('status',)

admin.site.register(PedidoProcura)

@admin.register(MensagemContacto)
class MensagemContactoAdmin(admin.ModelAdmin):
    list_display = ('nome', 'email', 'respondida', 'data_envio')
    list_filter = ('respondida',)
    readonly_fields = ('data_envio',)