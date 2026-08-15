resource "aws_instance" "jmeter" {
  ami                         = data.aws_ssm_parameter.al2023_ami.value
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  vpc_security_group_ids      = [aws_security_group.jmeter.id]
  iam_instance_profile        = aws_iam_instance_profile.jmeter.name
  associate_public_ip_address = var.associate_public_ip_address

  user_data = templatefile("${path.module}/user-data.sh.tftpl", {
    aws_region                    = var.aws_region
    jmeter_image                  = local.ecr_repository_url != "" ? "${local.ecr_repository_url}:latest" : ""
    jmeter_docker_cpus            = var.jmeter_docker_cpus
    jmeter_docker_memory          = var.jmeter_docker_memory
    jmeter_docker_memory_swap     = var.jmeter_docker_memory_swap
    jmeter_nofile                 = var.jmeter_nofile
    hard_runtime_grace_seconds    = var.hard_runtime_grace_seconds
  })

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_size_gb
    encrypted             = true
    delete_on_termination = true
  }

  tags = {
    Name = var.ec2_name_tag
  }
}
