"""Lo que la vigilancia ya avisó: stops, resumen del día y pasadas.

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-30

Una tabla nueva y nada más. Los avisos por correo de los stops (al entrar en
perforado, una vez; tras varias revisiones sin poder comprobarlo, con
enfriamiento) y el resumen de cada día necesitan recordar qué se avisó entre
pasadas, que son procesos distintos cada quince minutos. Sin ninguna fila, todo
está armado: lo primero que se vea, se avisa.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: Union[str, Sequence[str], None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotente, como las demás: una base creada con `create_all()` sobre los
    # modelos de ahora ya puede tenerla.
    if sa.inspect(op.get_bind()).has_table("avisos_enviados"):
        return
    op.create_table(
        "avisos_enviados",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tipo", sa.String(length=16), nullable=False),
        sa.Column("clave", sa.String(length=32), nullable=False),
        sa.Column("estado", sa.String(length=24), nullable=True),
        sa.Column("stop", sa.Float(), nullable=True),
        sa.Column("avisado_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seguidas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("atasco_avisado_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("detalle", sa.JSON(), nullable=True),
        sa.Column("actualizado_en", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tipo", "clave", name="uq_aviso_tipo_clave"),
    )


def downgrade() -> None:
    # Solo estado de trabajo de la vigilancia, ningún dato tuyo: sin la tabla, lo
    # ya avisado se vuelve a avisar una vez. Por eso esta sí se deshace.
    op.drop_table("avisos_enviados")
