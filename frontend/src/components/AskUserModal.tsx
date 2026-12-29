import React, { useState, useEffect } from 'react';
import { Modal, Input, Button, Space, Tag } from 'antd';
import { QuestionCircleOutlined } from '@ant-design/icons';

interface AskUserModalProps {
  visible: boolean;
  question: string;
  toolCallId: string;
  taskId: string;
  onReply: (toolCallId: string, answer: string) => void;
  onSkip: (toolCallId: string) => void;
  onClose: () => void;
}

const AskUserModal: React.FC<AskUserModalProps> = ({
  visible,
  question,
  toolCallId,
  taskId,
  onReply,
  onSkip,
  onClose,
}) => {
  const [answer, setAnswer] = useState('');

  useEffect(() => {
    if (visible) {
      setAnswer('');
    }
  }, [visible, toolCallId]);

  const handleSend = () => {
    if (answer.trim()) {
      onReply(toolCallId, answer.trim());
      onClose();
    }
  };

  const handleSkip = () => {
    onSkip(toolCallId);
    onClose();
  };

  return (
    <Modal
      title={
        <Space>
          <QuestionCircleOutlined style={{ color: '#4f46e5' }} />
          <span>Agent 需要你的确认</span>
          {taskId && <Tag style={{ fontSize: 11, margin: 0 }}>#{taskId.slice(0, 6)}</Tag>}
        </Space>
      }
      open={visible}
      onCancel={handleSkip}
      footer={null}
      width={480}
      centered
      maskClosable={false}
    >
      <div style={{ marginBottom: 16 }}>
        <div
          style={{
            padding: '12px 16px',
            background: '#f8fafc',
            border: '1px solid #e2e8f0',
            borderRadius: 8,
            fontSize: 14,
            lineHeight: 1.6,
            color: '#1e293b',
          }}
        >
          {question}
        </div>
      </div>

      <Input.TextArea
        value={answer}
        onChange={(e) => setAnswer(e.target.value)}
        placeholder="输入你的回复（Enter 发送，Shift+Enter 换行）..."
        rows={3}
        autoFocus
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            handleSend();
          }
        }}
      />

      <div style={{ marginTop: 16, display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
        <Button onClick={handleSkip}>跳过，由 AI 自主决定</Button>
        <Button type="primary" onClick={handleSend} disabled={!answer.trim()}>
          发送回复
        </Button>
      </div>
    </Modal>
  );
};

export default AskUserModal;
