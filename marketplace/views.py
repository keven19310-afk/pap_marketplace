from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout, get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q
from django.db import transaction
from decimal import Decimal, InvalidOperation
from .models import Produto, PropostaTroca, PedidoProcura, MensagemContacto, Encomenda
from .forms import ProdutoForm, PropostaTrocaForm, PedidoProcuraForm

User = get_user_model()
TAXA_ATIVACAO_TROCA = Decimal('5.00')

# Função auxiliar para calcular o carrinho guardado na sessão
def obter_dados_carrinho(request):
    carrinho = request.session.get('carrinho', {})
    itens = []
    total = Decimal('0.00')
    qtd_total = 0
    for prod_id, qtd in carrinho.items():
        produto = Produto.objects.filter(id=prod_id).first()
        if produto:
            subtotal = produto.preco * qtd
            total += subtotal
            qtd_total += qtd
            itens.append({
                'produto': produto,
                'quantidade': qtd,
                'subtotal': subtotal
            })
    return itens, total, qtd_total

# 1. Página Inicial / Catálogo com Pesquisa, Categoria, Troca e Ordenação
def lista_produtos(request):
    produtos = Produto.objects.filter(status='disponivel')
    
    categoria = request.GET.get('categoria')
    termo = request.GET.get('q')
    so_troca = request.GET.get('troca')
    ordem = request.GET.get('ordem', '-data_criacao')

    if categoria:
        produtos = produtos.filter(categoria__iexact=categoria)
    if termo:
        produtos = produtos.filter(
            Q(titulo__icontains=termo) | 
            Q(descricao__icontains=termo) | 
            Q(localizacao__icontains=termo)
        )
    if so_troca == '1':
        produtos = produtos.filter(aceita_troca=True)

    if ordem in ['preco', '-preco', '-data_criacao']:
        produtos = produtos.order_by(ordem)
    else:
        produtos = produtos.order_by('-data_criacao')

    itens_carrinho, total_carrinho, qtd_carrinho = obter_dados_carrinho(request)

    return render(request, 'home.html', {
        'produtos': produtos,
        'categoria_selecionada': categoria,
        'termo_pesquisa': termo,
        'so_troca': so_troca,
        'ordem_selecionada': ordem,
        'itens_carrinho': itens_carrinho,
        'total_carrinho': total_carrinho,
        'qtd_carrinho': qtd_carrinho,
    })

# 2. Criar Novo Anúncio (Imagem Obrigatória + Taxa de 5,00 € para Ativar Troca)
def criar_produto(request):
    if request.method == 'POST':
        form = ProdutoForm(request.POST, request.FILES)
        imagem = request.FILES.get('imagem')

        if not imagem:
            messages.error(request, 'É obrigatório escolher uma imagem para publicar o anúncio.')
            return render(request, 'produto.html', {'form': form, 'modo': 'criar'})

        if form.is_valid():
            produto = form.save(commit=False)

            if request.user.is_authenticated:
                vendedor = request.user
            else:
                vendedor = User.objects.first()
                if not vendedor:
                    vendedor = User.objects.create_user(username='anonimo', password='123')

            produto.vendedor = vendedor
            metodo_taxa_troca = request.POST.get('metodo_taxa_troca', 'mbway')

            if produto.aceita_troca:
                if metodo_taxa_troca == 'saldo':
                    if not request.user.is_authenticated or vendedor.saldo_disponivel < TAXA_ATIVACAO_TROCA:
                        messages.error(
                            request,
                            f'Saldo disponível insuficiente ({vendedor.saldo_disponivel} €) para pagar a taxa de ativação de troca (5,00 €). Escolhe MB Way ou Cartão.'
                        )
                        return render(request, 'produto.html', {'form': form, 'modo': 'criar'})

                with transaction.atomic():
                    if metodo_taxa_troca == 'saldo':
                        vendedor.saldo_disponivel -= TAXA_ATIVACAO_TROCA
                        vendedor.save()
                    produto.taxa_troca_paga = TAXA_ATIVACAO_TROCA
                    produto.save()

                messages.success(request, 'Anúncio publicado com opção de Troca ativa (Taxa de 5,00 € paga)!')
            else:
                produto.taxa_troca_paga = Decimal('0.00')
                produto.save()
                messages.success(request, 'Anúncio publicado com sucesso!')

            return redirect('lista_produtos')
    else:
        form = ProdutoForm()
    return render(request, 'produto.html', {'form': form, 'modo': 'criar'})

# 3. Ver Detalhes do Produto + Formulário de Proposta de Troca
def detalhe_produto(request, id):
    produto = get_object_or_404(Produto, id=id)
    form_troca = PropostaTrocaForm()
    propostas = PropostaTroca.objects.filter(produto_alvo=produto).order_by('-data_proposta')
    itens_carrinho, total_carrinho, qtd_carrinho = obter_dados_carrinho(request)
    
    pode_gerir = (
        request.user.is_superuser or 
        (request.user.is_authenticated and produto.vendedor == request.user) or
        (not request.user.is_authenticated and produto.vendedor.username in ['anonimo', 'anónimo'])
    )

    return render(request, 'produto.html', {
        'produto': produto,
        'modo': 'detalhe',
        'form_troca': form_troca,
        'propostas': propostas,
        'pode_gerir': pode_gerir,
        'itens_carrinho': itens_carrinho,
        'total_carrinho': total_carrinho,
        'qtd_carrinho': qtd_carrinho,
    })

# 4. Editar Produto
def editar_produto(request, id):
    produto = get_object_or_404(Produto, id=id)
    tinha_troca = produto.aceita_troca

    if request.method == 'POST':
        form = ProdutoForm(request.POST, request.FILES, instance=produto)
        if form.is_valid():
            produto_editado = form.save(commit=False)

            if not produto_editado.imagem:
                messages.error(request, 'O anúncio tem de ter uma imagem associada.')
                return render(request, 'produto.html', {'form': form, 'produto': produto, 'modo': 'editar'})

            # Se ativou troca agora e ainda não tinha pago a taxa de 5,00 €
            if produto_editado.aceita_troca and not tinha_troca and produto.taxa_troca_paga == Decimal('0.00'):
                metodo_taxa_troca = request.POST.get('metodo_taxa_troca', 'mbway')
                if metodo_taxa_troca == 'saldo':
                    if produto.vendedor.saldo_disponivel < TAXA_ATIVACAO_TROCA:
                        messages.error(request, 'Saldo disponível insuficiente para ativar a troca (5,00 €).')
                        return render(request, 'produto.html', {'form': form, 'produto': produto, 'modo': 'editar'})
                    produto.vendedor.saldo_disponivel -= TAXA_ATIVACAO_TROCA
                    produto.vendedor.save()
                produto_editado.taxa_troca_paga = TAXA_ATIVACAO_TROCA

            produto_editado.save()
            messages.success(request, 'Alterações guardadas com sucesso!')
            return redirect('detalhe_produto', id=produto.id)
    else:
        form = ProdutoForm(instance=produto)
    return render(request, 'produto.html', {'form': form, 'produto': produto, 'modo': 'editar'})

# 5. Apagar Produto
def apagar_produto(request, id):
    produto = get_object_or_404(Produto, id=id)
    if request.method == 'POST':
        produto.delete()
        messages.success(request, 'Anúncio apagado permanentemente.')
        return redirect('lista_produtos')
    return redirect('detalhe_produto', id=produto.id)

# 6. Marcar Produto como Vendido
def marcar_vendido(request, id):
    produto = get_object_or_404(Produto, id=id)
    if request.method == 'POST':
        produto.status = 'vendido'
        produto.save()
        messages.success(request, f'O artigo "{produto.titulo}" foi marcado como Vendido!')
    return redirect('detalhe_produto', id=produto.id)

# 7. Carrinho: Adicionar (com quantidade), Remover e Checkout com Escrow + 5%
def adicionar_carrinho(request, id):
    produto = get_object_or_404(Produto, id=id)

    if request.user.is_authenticated and produto.vendedor == request.user:
        messages.warning(request, 'Não podes adicionar o teu próprio artigo ao carrinho.')
        return redirect(request.META.get('HTTP_REFERER') or 'lista_produtos')

    carrinho = request.session.get('carrinho', {})
    prod_id = str(produto.id)
    
    try:
        qtd_escolhida = int(request.POST.get('quantidade', 1))
        if qtd_escolhida < 1:
            qtd_escolhida = 1
    except ValueError:
        qtd_escolhida = 1

    qtd_atual = carrinho.get(prod_id, 0)
    nova_qtd = qtd_atual + qtd_escolhida

    if nova_qtd <= produto.quantidade:
        carrinho[prod_id] = nova_qtd
        request.session['carrinho'] = carrinho
        messages.success(request, f'{qtd_escolhida}x "{produto.titulo}" adicionado(s) ao teu carrinho!')
    else:
        disponivel_restante = produto.quantidade - qtd_atual
        if disponivel_restante > 0:
            carrinho[prod_id] = produto.quantidade
            request.session['carrinho'] = carrinho
            messages.warning(request, f'Apenas foram adicionadas {disponivel_restante} unidades (limite máximo do stock atingido).')
        else:
            messages.warning(request, 'Já atingiste a quantidade máxima disponível deste artigo no carrinho.')
    
    pagina_anterior = request.META.get('HTTP_REFERER')
    if pagina_anterior:
        return redirect(pagina_anterior)
    return redirect('lista_produtos')

def remover_carrinho(request, id):
    carrinho = request.session.get('carrinho', {})
    prod_id = str(id)
    if prod_id in carrinho:
        del carrinho[prod_id]
        request.session['carrinho'] = carrinho
        messages.success(request, 'Artigo removido do carrinho.')
    return redirect('lista_produtos')

def finalizar_compra(request):
    if request.method == 'POST':
        if not request.user.is_authenticated:
            messages.warning(request, 'Inicia sessão ou cria uma conta para concluir a tua compra com proteção Segunda Vida.')
            return redirect('lista_produtos')

        itens_carrinho, total_carrinho, qtd_carrinho = obter_dados_carrinho(request)
        if not itens_carrinho:
            messages.warning(request, 'O teu carrinho está vazio.')
            return redirect('lista_produtos')

        metodo_pagamento = request.POST.get('metodo_pagamento', 'mbway')
        if metodo_pagamento not in ['mbway', 'cartao', 'saldo']:
            metodo_pagamento = 'mbway'

        for item in itens_carrinho:
            prod = item['produto']
            if prod.vendedor == request.user:
                messages.error(request, f'Não podes comprar o teu próprio artigo ("{prod.titulo}"). Remove-o do carrinho.')
                return redirect('lista_produtos')
            if item['quantidade'] > prod.quantidade or prod.status != 'disponivel':
                messages.error(request, f'Stock insuficiente para "{prod.titulo}". Atualiza o carrinho.')
                return redirect('lista_produtos')

        if metodo_pagamento == 'saldo' and request.user.saldo_disponivel < total_carrinho:
            messages.error(
                request,
                f'Saldo disponível insuficiente ({request.user.saldo_disponivel} €). Escolhe MB Way ou Cartão.'
            )
            return redirect('lista_produtos')

        with transaction.atomic():
            if metodo_pagamento == 'saldo':
                request.user.saldo_disponivel -= total_carrinho
                request.user.save()

            for item in itens_carrinho:
                produto = item['produto']
                qtd = item['quantidade']
                valor_total = item['subtotal']
                comissao = (valor_total * Decimal('0.05')).quantize(Decimal('0.01'))
                valor_liquido = valor_total - comissao

                Encomenda.objects.create(
                    comprador=request.user,
                    vendedor=produto.vendedor,
                    produto=produto,
                    quantidade=qtd,
                    valor_total=valor_total,
                    comissao_plataforma=comissao,
                    valor_liquido_vendedor=valor_liquido,
                    metodo_pagamento=metodo_pagamento,
                    status='paga_retida'
                )

                vendedor = produto.vendedor
                vendedor.saldo_cativo += valor_liquido
                vendedor.save()

                produto.quantidade = max(0, produto.quantidade - qtd)
                if produto.quantidade == 0:
                    produto.status = 'vendido'
                produto.save()

        request.session['carrinho'] = {}
        messages.success(
            request,
            f'Compra de {total_carrinho} € concluída! O valor está protegido em cofre até confirmares a receção.'
        )
    return redirect('lista_produtos')

# 8. Propor Troca e Responder Proposta de Troca
def propor_troca(request, id):
    produto = get_object_or_404(Produto, id=id)
    if request.method == 'POST':
        form = PropostaTrocaForm(request.POST, request.FILES)
        if form.is_valid():
            proposta = form.save(commit=False)
            proposta.produto_alvo = produto
            proposta.proprietario = produto.vendedor
            if request.user.is_authenticated:
                proposta.proponente = request.user
            else:
                usuario_padrao = User.objects.first()
                if not usuario_padrao:
                    usuario_padrao = User.objects.create_user(username='anonimo', password='123')
                proposta.proponente = usuario_padrao
            proposta.save()
            messages.success(request, 'A tua proposta de troca foi enviada ao vendedor!')
        else:
            messages.error(request, 'Verifica os dados da proposta de troca e tenta novamente.')
    return redirect('detalhe_produto', id=produto.id)

@login_required(login_url='/')
def responder_troca(request, id):
    proposta = get_object_or_404(PropostaTroca, id=id)
    produto_alvo = proposta.produto_alvo

    if not (request.user.is_superuser or proposta.proprietario == request.user):
        messages.error(request, 'Não tens permissão para responder a esta proposta.')
        return redirect('detalhe_produto', id=produto_alvo.id)

    if request.method == 'POST' and proposta.status == 'pendente':
        acao = request.POST.get('acao')
        with transaction.atomic():
            if acao == 'aceitar':
                proposta.status = 'aceite'
                proposta.save()

                produto_alvo.status = 'trocado'
                produto_alvo.save()

                PropostaTroca.objects.filter(
                    produto_alvo=produto_alvo, status='pendente'
                ).exclude(id=proposta.id).update(status='rejeitada')

                messages.success(
                    request,
                    f'Proposta de troca de {proposta.proponente.username} aceite! O artigo foi marcado como Trocado.'
                )
            elif acao == 'recusar':
                proposta.status = 'rejeitada'
                proposta.save()
                messages.info(request, f'Proposta de troca de {proposta.proponente.username} recusada.')

    return redirect('detalhe_produto', id=produto_alvo.id)

# 9. Autenticação (Entrar por Nome ou Email, Registar, Sair) e Painel da Conta
def entrar_view(request):
    if request.method == 'POST':
        identificador = request.POST.get('username', '').strip()
        password = request.POST.get('password')

        user = None
        if '@' in identificador:
            contas_email = User.objects.filter(email__iexact=identificador)
            for conta in contas_email:
                user = authenticate(request, username=conta.username, password=password)
                if user is not None:
                    break
        else:
            user = authenticate(request, username=identificador, password=password)

        if user is not None:
            login(request, user)
            messages.success(request, f'Bem-vindo de volta, {user.username}!')
            return redirect('lista_produtos')
        else:
            messages.error(request, 'Nome de utilizador/e-mail ou palavra-passe incorretos.')
    return redirect('lista_produtos')

def registar_view(request):
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password')
        if User.objects.filter(username=username).exists():
            messages.error(request, 'Esse nome de utilizador já está em uso.')
        elif email and User.objects.filter(email__iexact=email).exists():
            messages.error(request, 'Esse e-mail já está registado noutra conta.')
        else:
            user = User.objects.create_user(username=username, email=email, password=password)
            login(request, user)
            messages.success(request, f'Conta criada com sucesso! Bem-vindo, {user.username}.')
    return redirect('lista_produtos')

def sair_view(request):
    logout(request)
    messages.success(request, 'Terminaste a sessão.')
    return redirect('lista_produtos')

@login_required(login_url='/')
def meus_anuncios(request):
    produtos = Produto.objects.filter(vendedor=request.user).order_by('-data_criacao')
    vendas = Encomenda.objects.filter(vendedor=request.user).select_related('produto', 'comprador').order_by('-data_compra')
    compras = Encomenda.objects.filter(comprador=request.user).select_related('produto', 'vendedor').order_by('-data_compra')
    itens_carrinho, total_carrinho, qtd_carrinho = obter_dados_carrinho(request)

    return render(request, 'painel_conta.html', {
        'produtos': produtos,
        'vendas': vendas,
        'compras': compras,
        'itens_carrinho': itens_carrinho,
        'total_carrinho': total_carrinho,
        'qtd_carrinho': qtd_carrinho,
    })

@login_required(login_url='/')
def marcar_enviada(request, id):
    encomenda = get_object_or_404(Encomenda, id=id, vendedor=request.user)
    if request.method == 'POST' and encomenda.status == 'paga_retida':
        encomenda.status = 'enviada'
        encomenda.save()
        messages.success(request, f'Encomenda #{encomenda.id} marcada como Enviada! O comprador já pode confirmar a receção.')
    return redirect('meus_anuncios')

@login_required(login_url='/')
def confirmar_rececao(request, id):
    encomenda = get_object_or_404(Encomenda, id=id, comprador=request.user)
    if request.method == 'POST' and encomenda.status in ['paga_retida', 'enviada']:
        with transaction.atomic():
            encomenda.status = 'concluida'
            encomenda.save()

            vendedor = encomenda.vendedor
            vendedor.saldo_cativo = max(Decimal('0.00'), vendedor.saldo_cativo - encomenda.valor_liquido_vendedor)
            vendedor.saldo_disponivel += encomenda.valor_liquido_vendedor
            vendedor.save()

        messages.success(
            request,
            f'Receção confirmada! {encomenda.valor_liquido_vendedor} € foram libertados para o vendedor {encomenda.vendedor.username}.'
        )
    return redirect('meus_anuncios')

@login_required(login_url='/')
def levantar_saldo(request):
    if request.method == 'POST':
        metodo = request.POST.get('metodo_levantamento', 'mbway')
        destino = request.POST.get('destino', '').strip()
        valor_str = request.POST.get('valor', '').replace(',', '.').strip()

        try:
            valor = Decimal(valor_str).quantize(Decimal('0.01'))
        except (InvalidOperation, ValueError):
            messages.error(request, 'Insere um valor numérico válido para o levantamento.')
            return redirect('meus_anuncios')

        if valor <= Decimal('0.00'):
            messages.error(request, 'O valor do levantamento tem de ser superior a 0,00 €.')
            return redirect('meus_anuncios')

        if valor > request.user.saldo_disponivel:
            messages.error(request, f'Saldo disponível insuficiente ({request.user.saldo_disponivel} €).')
            return redirect('meus_anuncios')

        if not destino:
            messages.error(request, 'Indica o número de telemóvel MB Way ou o IBAN de destino.')
            return redirect('meus_anuncios')

        with transaction.atomic():
            request.user.saldo_disponivel -= valor
            request.user.save()

        nome_metodo = 'MB Way' if metodo == 'mbway' else 'Transferência IBAN'
        messages.success(
            request,
            f'Pedido de levantamento de {valor} € via {nome_metodo} ({destino}) processado com sucesso!'
        )
    return redirect('meus_anuncios')

# 10. Suporte
def enviar_contacto(request):
    if request.method == 'POST':
        nome = request.POST.get('nome')
        email = request.POST.get('email')
        mensagem = request.POST.get('mensagem')

        if nome and email and mensagem:
            MensagemContacto.objects.create(
                nome=nome,
                email=email,
                mensagem=mensagem
            )
            messages.success(request, f'Obrigado pelo teu contacto, {nome}! A tua mensagem foi enviada para o Suporte.')
    return redirect('lista_produtos')