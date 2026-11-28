from sqlalchemy import create_engine, Column, Integer, String, ForeignKey
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
# 数据库连接串，和compose.yml保持一致
DB_URL = "postgresql+psycopg2://aiops:Aiops2026@127.0.0.1:15435/aiops_bgp"
Base = declarative_base()
class AiopsRouter(Base):
    __tablename__ = "aiops_router"
    id = Column(Integer, primary_key=True, autoincrement=True)          #autoincrement=True 自增
    name = Column(String, unique=True, nullable=False)
    host = Column(String, nullable=False)
    # 关系：一台router 多个interface；一台router 1个bgp
    interfaces = relationship("AiopsInterface", back_populates="router", cascade="all, delete-orphan")      #关联AiopsInterface表,双向关联标记router
    bgp = relationship("AiopsBgp", back_populates="router", uselist=False, cascade="all, delete-orphan")
class AiopsInterface(Base):
    __tablename__ = "aiops_interface"
    id = Column(Integer, primary_key=True, autoincrement=True)
    router_id = Column(Integer, ForeignKey("aiops_router.id"), nullable=False)          #外键aiops_router.id指aiops_router表的id
    name = Column(String, nullable=False)
    address = Column(String, nullable=False)
    mask = Column(String, nullable=False)
    description = Column(String)
    router = relationship("AiopsRouter", back_populates="interfaces")
class AiopsBgp(Base):
    __tablename__ = "aiops_bgp"
    id = Column(Integer, primary_key=True, autoincrement=True)
    router_id = Column(Integer, ForeignKey("aiops_router.id"), unique=True, nullable=False)
    local_as = Column(Integer, nullable=False)
    router_id_value = Column(String, nullable=False)
    router = relationship("AiopsRouter", back_populates="bgp")
    neighbors = relationship("AiopsNeighbor", back_populates="bgp", cascade="all, delete-orphan")
    networks = relationship("AiopsNetwork", back_populates="bgp", cascade="all, delete-orphan")
class AiopsNeighbor(Base):
    __tablename__ = "aiops_neighbor"
    id = Column(Integer, primary_key=True, autoincrement=True)
    bgp_id = Column(Integer, ForeignKey("aiops_bgp.id"), nullable=False)
    peer_ip = Column(String, nullable=False)
    remote_as = Column(Integer, nullable=False)
    bgp = relationship("AiopsBgp", back_populates="neighbors")
class AiopsNetwork(Base):
    __tablename__ = "aiops_network"
    id = Column(Integer, primary_key=True, autoincrement=True)
    bgp_id = Column(Integer, ForeignKey("aiops_bgp.id"), nullable=False)
    prefix = Column(String, nullable=False)
    mask = Column(String, nullable=False)
    bgp = relationship("AiopsBgp", back_populates="networks")
def session_factory():
    engine = create_engine(DB_URL)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return SessionLocal
