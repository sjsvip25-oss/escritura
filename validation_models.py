"""Typed input boundaries for company, bank and password change."""
from pydantic import BaseModel, Field
from typing import Literal
class CompanyInput(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    scope: Literal["personal", "organization"] | None = None
    organization_id: str | None = Field(default=None, max_length=80)
    revision: str | None = Field(default=None, max_length=64)
    legal: str = Field(min_length=1, max_length=200)
    trade: str | None = Field(default='', max_length=200)
    cnpj: str | None = Field(default='', max_length=40)
    internal: str | None = Field(default='', max_length=200)
class BankInput(BaseModel):
    code: str | int
    label: str | None = Field(default='', max_length=200)
class PasswordChange(BaseModel):
    current: str = Field(max_length=200, repr=False)
    password: str = Field(min_length=12, max_length=200, repr=False)

# Internal typed boundaries: keep the existing dict-shaped HTTP contract and its
# historical status codes; never coerce 1, 'true', or other truthy values.
from pydantic import StrictBool, TypeAdapter, ValidationError

class UserActivationInput(BaseModel):
    active: StrictBool

class OrganizationMemberAction(BaseModel):
    remove: StrictBool = False

_STRICT_BOOL = TypeAdapter(StrictBool)

def explicit_confirmation(value: object) -> bool:
    """Only a JSON boolean true authorizes a sensitive confirmation."""
    try:
        return _STRICT_BOOL.validate_python(value) is True
    except ValidationError:
        return False
