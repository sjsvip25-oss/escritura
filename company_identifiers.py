"""CNPJ check digits (numeric and alphanumeric), not a registry-status check.
Reference: Receita Federal, IN RFB 2229/2024 and CNPJ alphanumeric DV guidance.
https://www.gov.br/receitafederal/pt-br/assuntos/noticias/2024/outubro/cnpj-tera-letras-e-numeros-a-partir-de-julho-de-2026
"""
import re


def valid_cnpj(value):
    if not isinstance(value,str): return None
    value=value.strip()
    if not re.fullmatch(r'[0-9A-Za-z./\-]+',value): return None
    n=re.sub(r'[./\-]','',value).upper()
    if not re.fullmatch(r'[0-9A-Z]{12}[0-9]{2}',n) or len(set(n))==1: return None
    for i,weights in ((12,(5,4,3,2,9,8,7,6,5,4,3,2)),(13,(6,5,4,3,2,9,8,7,6,5,4,3,2))):
        remainder=sum((ord(char)-48)*weight for char,weight in zip(n[:i],weights))%11
        if int(n[i]) != (0 if remainder<2 else 11-remainder): return None
    return n
