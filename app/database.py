from sqlalchemy import create_engine, Column, Integer, String, Text, ForeignKey, DateTime, Table
from sqlalchemy.orm import declarative_base, sessionmaker, relationship
from datetime import datetime
import json
from app.config import settings

# SQLite configuration
engine = create_engine(
    settings.DATABASE_URL, 
    connect_args={"check_same_thread": False} if settings.DATABASE_URL.startswith("sqlite") else {}
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# Many-to-many relationship table between Selection and Node
selection_node_association = Table(
    'selection_node',
    Base.metadata,
    Column('selection_id', String(36), ForeignKey('selection.id', ondelete="CASCADE"), primary_key=True),
    Column('node_id', String(100), ForeignKey('node.id', ondelete="CASCADE"), primary_key=True)
)

class Document(Base):
    __tablename__ = 'document'
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    
    versions = relationship("DocumentVersion", back_populates="document", cascade="all, delete-orphan")

class DocumentVersion(Base):
    __tablename__ = 'document_version'
    
    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey('document.id', ondelete="CASCADE"), nullable=False)
    version_num = Column(Integer, nullable=False)
    pdf_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    document = relationship("Document", back_populates="versions")
    nodes = relationship("Node", back_populates="version", cascade="all, delete-orphan")
    selections = relationship("Selection", back_populates="version", cascade="all, delete-orphan")

class Node(Base):
    __tablename__ = 'node'
    
    id = Column(String(100), primary_key=True) # e.g. "v1_sec_1.1" or similar unique string
    logical_node_id = Column(String(100), nullable=False, index=True) # stays same across versions, e.g. "sec_1.1"
    version_id = Column(Integer, ForeignKey('document_version.id', ondelete="CASCADE"), nullable=False)
    heading = Column(String(255), nullable=False)
    level = Column(Integer, nullable=False)
    body_text = Column(Text, nullable=False)
    section_number = Column(String(50), nullable=False)
    parent_id = Column(String(100), ForeignKey('node.id', ondelete="SET NULL"), nullable=True)
    content_hash = Column(String(64), nullable=False)
    node_order = Column(Integer, nullable=False)
    
    version = relationship("DocumentVersion", back_populates="nodes")
    parent = relationship("Node", remote_side=[id], backref="children_nodes")
    selections = relationship("Selection", secondary=selection_node_association, back_populates="nodes")

    def to_dict(self):
        return {
            "id": self.id,
            "logical_node_id": self.logical_node_id,
            "version_id": self.version_id,
            "heading": self.heading,
            "level": self.level,
            "body_text": self.body_text,
            "section_number": self.section_number,
            "parent_id": self.parent_id,
            "content_hash": self.content_hash,
            "node_order": self.node_order
        }

class Selection(Base):
    __tablename__ = 'selection'
    
    id = Column(String(36), primary_key=True) # UUID string
    name = Column(String(255), nullable=False)
    version_id = Column(Integer, ForeignKey('document_version.id', ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    version = relationship("DocumentVersion", back_populates="selections")
    nodes = relationship("Node", secondary=selection_node_association, back_populates="selections")

def init_db():
    Base.metadata.create_all(bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
