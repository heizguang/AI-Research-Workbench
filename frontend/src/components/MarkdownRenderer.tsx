import React, { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Button, message } from 'antd';
import { CheckOutlined, CopyOutlined } from '@ant-design/icons';
import { copyToClipboard } from '../utils';

interface MarkdownRendererProps {
  content: string;
  variant?: 'default' | 'compact';
  className?: string;
}

const CodeBlock: React.FC<{ language?: string; code: string }> = ({ language, code }) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    const ok = await copyToClipboard(code);
    if (ok) {
      setCopied(true);
      message.success('代码已复制');
      setTimeout(() => setCopied(false), 1800);
    } else {
      message.error('复制失败');
    }
  };

  return (
    <div className="md-code-block">
      <div className="md-code-header">
        <span className="md-code-lang">{language || 'text'}</span>
        <Button
          type="text"
          size="small"
          icon={copied ? <CheckOutlined style={{ color: '#4ade80' }} /> : <CopyOutlined />}
          onClick={handleCopy}
          className="md-code-copy-btn"
        >
          {copied ? '已复制' : '复制'}
        </Button>
      </div>
      <pre className="md-code-pre">
        <code>{code}</code>
      </pre>
    </div>
  );
};

const MarkdownRenderer: React.FC<MarkdownRendererProps> = ({
  content,
  variant = 'default',
  className = '',
}) => {
  const rootClass = [
    'markdown-body',
    variant === 'compact' ? 'markdown-body--compact' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <div className={rootClass}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          table: ({ children }) => (
            <div className="md-table-wrapper">
              <table>{children}</table>
            </div>
          ),
          a: ({ href, children }) => {
            const cleanHref = (href || '').trim();
            if (!cleanHref || cleanHref === '#' || !/^https?:\/\//i.test(cleanHref)) {
              return <span>{children}</span>;
            }
            return (
              <a href={cleanHref} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            );
          },
          pre: ({ children }) => <>{children}</>,
          code: ({ className: codeClassName, children, ...rest }) => {
            const match = /language-([\w-]+)/.exec(codeClassName || '');
            const text = String(children ?? '').replace(/\n$/, '');
            const isBlock = Boolean(match) || text.includes('\n');
            if (isBlock) {
              return <CodeBlock language={match?.[1]} code={text} />;
            }
            return (
              <code className="md-inline-code" {...rest}>
                {children}
              </code>
            );
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
};

export default MarkdownRenderer;
