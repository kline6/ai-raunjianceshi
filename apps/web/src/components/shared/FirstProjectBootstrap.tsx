import { FolderTree } from "lucide-react";
import { useState } from "react";

import { CreateProjectDialog } from "@/components/cases/CreateProjectDialog";
import { EmptyState } from "@/components/shared/EmptyState";

import { usePermissions } from "@/hooks/use-permissions";

/**
 * 共用的首个项目引导（dogfood 阻塞项 #1）。全新的 ZERO 安装
 * 有默认工作区却没有项目；每个项目作用域的查询都会 422
 * 没有活动项目，因此各页面短路到创建项目
 * 在任何数据 hook 运行之前提示。用于用例页面与
 * 仪表盘，这样两者都不会在无项目的工作区上走进死路。
 */
export function FirstProjectBootstrap(): React.ReactElement {
  const { role, isOwner, isAdmin } = usePermissions();
  if (!role) {
    return (
      <EmptyState
        icon={FolderTree}
        title="请先加入或创建工作区"
        subtitle="你可以在通知中查看邀请，也可以创建自己的工作区。"
      />
    );
  }
  // POST /projects 只接受工作区 OWNER / ADMIN，能写用例不代表能创建项目。
  if (!isOwner && !isAdmin) {
    return (
      <EmptyState
        icon={FolderTree}
        title="此工作区中还没有项目"
        subtitle="请联系工作区所有者或管理员创建项目。"
      />
    );
  }
  return <CreateFirstProject />;
}

function CreateFirstProject(): React.ReactElement {
  const [open, setOpen] = useState(false);
  return (
    <>
      <EmptyState
        icon={FolderTree}
        title="创建你的第一个项目"
        subtitle="项目用于存放测试集与测试用例。创建一个项目即可开始测试。"
        action={{ label: "新建项目", variant: "default", onClick: () => setOpen(true) }}
      />
      <CreateProjectDialog
        open={open}
        onClose={() => {
          setOpen(false);
        }}
      />
    </>
  );
}
