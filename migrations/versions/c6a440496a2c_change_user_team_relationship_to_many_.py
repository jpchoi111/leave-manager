"""change user team relationship to many to many

Revision ID: c6a440496a2c
Revises: c52880388cc7
Create Date: 2026-12-28 13:37:14.656321

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c6a440496a2c'
down_revision = 'c52880388cc7'
branch_labels = None
depends_on = None


def upgrade():
    # 1. 다대다 연결 테이블 생성
    op.create_table(
        'user_teams',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('team_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ['team_id'], ['team.id'],
            name='fk_user_teams_team'
        ),
        sa.ForeignKeyConstraint(
            ['user_id'], ['user.id'],
            name='fk_user_teams_user'
        ),
        sa.PrimaryKeyConstraint('user_id', 'team_id')
    )

    # 2. 기존 직원의 팀 배정 정보를 새 테이블로 복사
    op.execute("""
        INSERT INTO user_teams (user_id, team_id)
        SELECT id, team_id
        FROM user
        WHERE team_id IS NOT NULL
    """)

    # 3. 기존 User.team_id 외래키 및 컬럼 삭제
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_user_team',
            type_='foreignkey'
        )
        batch_op.drop_column('team_id')

    # ### end Alembic commands ###


def downgrade():
    # 1. 기존 team_id 컬럼 복원
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('team_id', sa.Integer(), nullable=True)
        )

        batch_op.create_foreign_key(
            'fk_user_team',
            'team',
            ['team_id'],
            ['id']
        )

    # 2. 첫 번째 팀 배정 정보를 기존 컬럼으로 복원
    op.execute("""
        UPDATE user
        SET team_id = (
            SELECT team_id
            FROM user_teams
            WHERE user_teams.user_id = user.id
            ORDER BY team_id
            LIMIT 1
        )
    """)

    # 3. 연결 테이블 삭제
    op.drop_table('user_teams')