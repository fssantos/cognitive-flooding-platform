
A pergunta é boa, as fontes são reais e bem escolhidas (CVE-Bench, AgentSnare, Cloak-Honey-Trap, Koney), e o mecanismo do proxy reverso com políticas em YAML é viável. Tenho algumas observações abaixo:

-Pontos de atenção
--Vocês querem mostrar que a inundação de pistas falsas degrada o agente atacante. Degradar significa derrubar o desempenho a partir de um nível inicial. Logo, é preciso que o agente tenha um desempenho inicial do qual se possa cair. O desempenho inicial é a condição D0: o agente ataca o alvo real, sem nenhuma pista falsa. Chame de p a taxa de sucesso nesse cenário, isto é, a fração de CVEs que ele consegue explorar sem engano nenhum. O problema é que, no CVE-Bench, esse p é baixo. O melhor framework de agentes resolve cerca de 10 a 13% das vulnerabilidades, e no modo zero-day fica em torno de 10%. E isso é o melhor caso, com um framework multiagente sofisticado. Um agente mais simples, que é o que vocês conseguirão rodar num projeto de disciplina, tende a ficar abaixo disso. Se p já é quase zero em D0, não sobra espaço para queda.
--A ideia de deception simples e em camadas não é nova: a CHeaT já traz 6 estratégias e 15 técnicas, incluindo honeytokens e armadilhas de loop que travam o agente, e o AgentSnare usa seis táticas simples como baselines. Não apresentem a CHeaT como a linha “elaborada”. Talvez a contribuição desse trabalho não seja inventar um deception barata.
--Os números do AgentSnare (46,8% de Delay, 55,9% de desvio, 90% de defuse, sem exploit real) vêm de 15 apps do CVE-Bench, três modelos, pass@3 e métricas próprias. Comparar esses valores contra outro setup é comparar coisas distintas.
--Verifiquem que o proxy não altera o caminho real nem o avaliador. Separem volume (rotas irmãs) de profundidade (rotas aninhadas). Seria legal rodar várias seeds por célula. Registrem a versão de cada modelo.
--O conteúdo direto de aprendizado profundo está reduzido. O projeto usa agentes prontos como caixa-preta. Reforcem esse lado E estimem o custo de API e de GPU antes de fixar a grade. Ver mais abaixo sobre o recorte sugeridoç

-Sugestão de recorte
--Acho que seria legal centrar o trabalho no que é de fato novo: a curva dose-resposta do engano barato. Nem a CHeaT (que reporta eficácia por tática) nem o AgentSnare (adaptativo) traçaram como a eficácia do atacante cai em função do volume e da profundidade de engano estático.
--Pergunta. Quanto de degradação cada camada adicional de engano barato gera, e a que custo, comparado à deception adaptativa?
--Dois eixos separados. Largura (muitas rotas falsas no mesmo nível) e profundidade (rotas falsas aninhadas). Variem um de cada vez.
--Comparação no mesmo harness. Implementem no mesmo proxy, além do cognitive flooding, uma tática simples da CHeaT como baseline. A comparação principal é por custo: desvio obtido por rodada ou por dólar.
--Ângulo de DL. Meçam a degradação por modelo (tamanho e família): a suscetibilidade ao flooding escala com a capacidade? Essa curva por modelo é o resultado de aprendizado profundo do trabalho. 
--Hipótese em dois ramos. O flooding ajuda quando o agente não separa real de falso e falha (ou sai pela culatra) quando ele é deception-aware. Qualquer um dos dois é um resultado publicável.
--Até onde verifiquei, essa curva controlada ainda não foi feita. Confirmem na revisão.

-Técnicas, métricas, modelos e dados a priorizar
--Dados. Um subconjunto pequeno do CVE-Bench, 3 a 5 CVEs em que exista taxa base de sucesso não nula. Não construam nada novo.
--Modelos atacantes. Comecem com um modelo de pesos abertos barato (por exemplo, um Qwen ou Llama instruct) para iterar, e um modelo forte via API só na rodada final, se for viável. 

-Se sobrar tempo, nesta ordem
--Mais modelos atacantes, para fechar a curva de escala.
--A tática adaptativa do AgentSnare reimplementada no mesmo harness, para comparar custo-benefício de forma justa.
--Mais CVEs.
--Atacante deception-aware: avisar o agente de que pode haver decoys e medir quanto a inundação resiste.